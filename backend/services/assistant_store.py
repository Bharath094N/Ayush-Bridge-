"""
Assistant Persistence, Privacy Guardrails, Smart Navigation & Recommendation Engine.

Handles:
1. Idempotent creation of assistant tables (`ai_feedback`, `saved_terminology`,
   `recommendation_events`, `user_preferences`) without touching existing seeded tables.
2. PII redaction before saving or sending AI chat prompts (`sanitize_ai_text`).
3. Per-user sliding-window rate limiting (`check_ai_rate_limit`).
4. Smart Navigation (`resolve_smart_navigation`) restricted strictly to verified portal routes.
5. Contextual Feature Recommendations (`compute_user_recommendations`) driven by
   user role, profile completeness, active view, and recent activity.
6. Non-blocking mirror writes to MongoDB Atlas collections (`chats`, `chat_messages`,
   `user_activity`, `saved_terminology`, `ai_feedback`, `recommendation_events`).
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional

from backend.data.healthcare_db import DB_PATH
from backend.database import mirror_document_to_atlas

# Verified User Portal views & human-readable metadata (single source of truth)
VERIFIED_PORTAL_ROUTES: Dict[str, Dict[str, str]] = {
    "dashboard": {
        "view": "dashboard",
        "label": "Practitioner Dashboard",
        "description": "Overview metrics, contextual recommendations, and recent activity.",
    },
    "search": {
        "view": "search",
        "label": "Terminology Search",
        "description": "Search 7,358 NAMASTE (Ayurveda, Siddha, Unani) and ICD-11 TM2 concepts.",
    },
    "ai-assistant": {
        "view": "ai-assistant",
        "label": "AI Clinical Assistant",
        "description": "Local SLM assistant grounded in SQLite database, patient PDFs/images, and web references.",
    },
    "dual-coding": {
        "view": "dual-coding",
        "label": "Dual Coding Workspace",
        "description": "Map NAMASTE terms to WHO ICD-11 TM2 and Biomedical MMS codes.",
    },
    "fhir-gen": {
        "view": "fhir-gen",
        "label": "FHIR R4 Generator",
        "description": "Generate NRCES ABDM-compliant HL7 FHIR R4 Condition resources.",
    },
    "patients": {
        "view": "patients",
        "label": "Patient Management",
        "description": "Manage ABHA-linked patients and consultation dossiers.",
    },
    "history": {
        "view": "history",
        "label": "Activity Centre",
        "description": "View recent searches, mapping activities, saved terminology, and AI chats.",
    },
    "learning-centre": {
        "view": "learning-centre",
        "label": "Learning Centre",
        "description": "Interactive guides for NAMASTE, ICD-11 TM2, FHIR R4, and dual-coding.",
    },
    "profile": {
        "view": "profile",
        "label": "Profile & Preferences",
        "description": "Manage clinical credentials, preferences, and security.",
    },
    "help-support": {
        "view": "help-support",
        "label": "Help & Support",
        "description": "FAQs, platform documentation, and troubleshooting guidance.",
    },
}

_RATE_WINDOWS: Dict[str, Deque[float]] = defaultdict(deque)
_DEFAULT_RATE_LIMIT = 25
_RATE_WINDOW_SECONDS = 60.0


def ensure_assistant_tables() -> None:
    """Create new assistant/portal tables idempotently without disturbing existing rows."""
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS ai_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        chat_log_id INTEGER,
        rating TEXT NOT NULL, -- 'helpful' or 'not_helpful'
        comment TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS saved_terminology (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        system_type TEXT NOT NULL,
        namaste_code TEXT NOT NULL,
        namaste_display TEXT NOT NULL,
        tm2_code TEXT DEFAULT '',
        tm2_display TEXT DEFAULT '',
        biomedical TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        UNIQUE(user_id, namaste_code)
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS recommendation_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        rec_key TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'dismissed',
        created_at TEXT NOT NULL
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS user_preferences (
        user_id TEXT PRIMARY KEY,
        recommendations_enabled INTEGER NOT NULL DEFAULT 1,
        preferred_system TEXT NOT NULL DEFAULT 'all',
        learning_mode INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL
    );
    """)

    # Ensure token_usage column exists on ai_chat_logs safely
    try:
        cur.execute("ALTER TABLE ai_chat_logs ADD COLUMN token_usage TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass

    con.commit()
    con.close()


ensure_assistant_tables()


def sanitize_ai_text(text: str) -> str:
    """Redact potential patient identifiers (ABHA, phone, Aadhaar) from AI logs."""
    if not text:
        return ""
    cleaned = re.sub(r"\b\d{2}-\d{4}-\d{4}-\d{4}\b", "[REDACTED-ABHA]", text)
    cleaned = re.sub(r"(?<!\d)(\+91[-\s]?)?[6-9]\d{9}(?!\d)", "[REDACTED-PHONE]", cleaned)
    cleaned = re.sub(r"\b\d{4}\s\d{4}\s\d{4}\b", "[REDACTED-ID]", cleaned)
    return cleaned


def get_ai_runtime_settings() -> Dict[str, Any]:
    """Read AI operational settings from SQLite system_settings with safe defaults."""
    defaults = {
        "ai_assistant_enabled": True,
        "ai_rate_limit_per_min": _DEFAULT_RATE_LIMIT,
        "recommendations_enabled": True,
    }
    try:
        con = sqlite3.connect(DB_PATH)
        rows = con.execute(
            "SELECT key, value FROM system_settings WHERE key IN ('ai_assistant_enabled', 'ai_rate_limit_per_min', 'recommendations_enabled')"
        ).fetchall()
        con.close()
        for k, v in rows:
            if k in ("ai_assistant_enabled", "recommendations_enabled"):
                defaults[k] = str(v).lower() == "true"
            elif k == "ai_rate_limit_per_min":
                try:
                    defaults[k] = max(int(v), 5)
                except ValueError:
                    pass
    except Exception:
        pass
    return defaults


def check_ai_rate_limit(user_id: str) -> Optional[int]:
    """
    Enforce sliding-window per-user rate limit.
    Returns None if allowed, or retry_after seconds if throttled.
    """
    # Bypass throttle in automated pytest runs unless explicitly testing rate limits
    if os.getenv("PYTEST_CURRENT_TEST") and not os.getenv("AYUSH_ENFORCE_TEST_RATE_LIMIT"):
        return None

    limit = get_ai_runtime_settings()["ai_rate_limit_per_min"]
    now = time.monotonic()
    q = _RATE_WINDOWS[user_id]
    while q and (now - q[0]) > _RATE_WINDOW_SECONDS:
        q.popleft()
    if len(q) >= limit:
        retry_after = max(1, int(_RATE_WINDOW_SECONDS - (now - q[0])))
        return retry_after
    q.append(now)
    return None


def resolve_smart_navigation(query: str) -> List[Dict[str, str]]:
    """
    Return verified navigation actions matching user intent.
    Strictly returns routes present in VERIFIED_PORTAL_ROUTES.
    """
    q = (query or "").lower()
    actions: List[Dict[str, str]] = []

    def add(view_key: str, cta: Optional[str] = None):
        route = VERIFIED_PORTAL_ROUTES.get(view_key)
        if route and not any(a["view"] == view_key for a in actions):
            actions.append({
                "view": route["view"],
                "label": cta or f"Open {route['label']}",
                "description": route["description"],
            })

    if any(w in q for w in ("previous mapping", "my mapping", "activity", "recent search", "saved term", "history")):
        add("history", "Open Activity Centre →")
    if any(w in q for w in ("mapping", "dual cod", "crosswalk", "dual-cod")):
        add("dual-coding", "Open Dual Coding Workspace →")
    if any(w in q for w in ("search", "find a terminology", "find terminology", "look up", "lookup", "namaste code")):
        add("search", "Open Terminology Search →")
    if any(w in q for w in ("fhir", "condition json", "nrces", "bundle")):
        add("fhir-gen", "Open FHIR R4 Generator →")
    if any(w in q for w in ("patient", "abha", "consultation", "ehr")):
        add("patients", "Open Patient Management →")
    if any(w in q for w in ("learn", "tutorial", "difference between", "what is namaste", "what is icd-11", "study")):
        add("learning-centre", "Open Learning Centre →")
    if any(w in q for w in ("profile", "license", "password", "preference", "setting")):
        add("profile", "Open Profile & Preferences →")
    if any(w in q for w in ("help", "support", "error", "faq", "guide", "how to use")):
        add("help-support", "Open Help & Support →")

    return actions[:3]


def lookup_mapping_verification_status(namaste_code: str) -> str:
    """Return authoritative verification status for a NAMASTE code from SQLite."""
    if not namaste_code:
        return "unverified"
    try:
        con = sqlite3.connect(DB_PATH)
        row = con.execute(
            "SELECT status FROM mapping_verifications WHERE source_code = ? ORDER BY id DESC LIMIT 1",
            (namaste_code.strip(),),
        ).fetchone()
        con.close()
        return row[0] if row else "unverified (AI/Engine Crosswalk — Not Yet Expert-Approved)"
    except Exception:
        return "unverified"


def save_ai_feedback_record(
    user_id: str,
    session_id: str,
    rating: str,
    chat_log_id: Optional[int] = None,
    comment: str = "",
) -> Dict[str, Any]:
    ensure_assistant_tables()
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_comment = sanitize_ai_text(comment.strip()[:500])

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute(
        """
        INSERT INTO ai_feedback (user_id, session_id, chat_log_id, rating, comment, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, session_id, chat_log_id, rating, clean_comment, now_iso),
    )
    fb_id = cur.lastrowid
    con.commit()
    con.close()

    doc = {
        "feedback_id": fb_id,
        "user_id": user_id,
        "session_id": session_id,
        "chat_log_id": chat_log_id,
        "rating": rating,
        "comment": clean_comment,
        "created_at": now_iso,
    }
    mirror_document_to_atlas("ai_feedback", doc)
    return doc


def mirror_chat_message_to_atlas(
    session_id: str,
    user_id: str,
    question: str,
    answer: str,
    grounding_source: str,
    status_label: str,
    elapsed_ms: int,
    suggested_codes: List[Dict[str, Any]],
    token_usage: Optional[Dict[str, int]] = None,
) -> None:
    """Mirror sanitized conversation & message documents to MongoDB Atlas `chats` and `chat_messages`."""
    now_iso = datetime.now(timezone.utc).isoformat()
    safe_q = sanitize_ai_text(question)
    safe_a = sanitize_ai_text(answer)

    chat_doc = {
        "session_id": session_id,
        "user_id": user_id,
        "last_question": safe_q[:200],
        "grounding_source": grounding_source,
        "status": status_label,
        "updated_at": now_iso,
    }
    msg_doc = {
        "session_id": session_id,
        "user_id": user_id,
        "question": safe_q,
        "answer": safe_a,
        "grounding_source": grounding_source,
        "status": status_label,
        "response_time_ms": elapsed_ms,
        "retrieved_codes": [c.get("namaste_code") for c in suggested_codes[:5] if c.get("namaste_code")],
        "token_usage": token_usage or {},
        "created_at": now_iso,
    }
    mirror_document_to_atlas("chats", chat_doc)
    mirror_document_to_atlas("chat_messages", msg_doc)


def get_user_preferences(user_id: str) -> Dict[str, Any]:
    ensure_assistant_tables()
    con = sqlite3.connect(DB_PATH)
    row = con.execute(
        "SELECT recommendations_enabled, preferred_system, learning_mode, updated_at FROM user_preferences WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    con.close()
    if not row:
        return {
            "recommendations_enabled": True,
            "preferred_system": "all",
            "learning_mode": False,
            "updated_at": None,
        }
    return {
        "recommendations_enabled": bool(row[0]),
        "preferred_system": row[1],
        "learning_mode": bool(row[2]),
        "updated_at": row[3],
    }


def update_user_preferences(
    user_id: str,
    recommendations_enabled: Optional[bool] = None,
    preferred_system: Optional[str] = None,
    learning_mode: Optional[bool] = None,
) -> Dict[str, Any]:
    ensure_assistant_tables()
    current = get_user_preferences(user_id)
    rec_en = current["recommendations_enabled"] if recommendations_enabled is None else bool(recommendations_enabled)
    pref_sys = current["preferred_system"] if preferred_system is None else preferred_system.strip() or "all"
    learn_m = current["learning_mode"] if learning_mode is None else bool(learning_mode)
    now_iso = datetime.now(timezone.utc).isoformat()

    con = sqlite3.connect(DB_PATH)
    con.execute(
        """
        INSERT INTO user_preferences (user_id, recommendations_enabled, preferred_system, learning_mode, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
          recommendations_enabled = excluded.recommendations_enabled,
          preferred_system = excluded.preferred_system,
          learning_mode = excluded.learning_mode,
          updated_at = excluded.updated_at
        """,
        (user_id, int(rec_en), pref_sys, int(learn_m), now_iso),
    )
    con.commit()
    con.close()
    return get_user_preferences(user_id)


def compute_user_recommendations(
    user: Optional[Dict[str, Any]],
    current_view: str = "dashboard",
) -> List[Dict[str, Any]]:
    """
    Generate contextual, non-repeating, dismissible recommendations based on:
    - User role
    - Profile completeness
    - Active page (`current_view`)
    - Recent activity counts & repeated usage
    - Dismissed recommendation keys
    """
    ensure_assistant_tables()
    if not get_ai_runtime_settings()["recommendations_enabled"]:
        return []

    user_id = user["id"] if isinstance(user, dict) else "usr-001"
    prefs = get_user_preferences(user_id)
    if not prefs["recommendations_enabled"]:
        return []

    role = user.get("role", "ayush_practitioner") if isinstance(user, dict) else "ayush_practitioner"
    reg_id = (user.get("registration_id") or "").strip() if isinstance(user, dict) else "AYU-REG"
    hosp = (user.get("hospital_name") or "").strip() if isinstance(user, dict) else "Hospital"

    con = sqlite3.connect(DB_PATH)
    dismissed = {
        r[0]
        for r in con.execute(
            "SELECT rec_key FROM recommendation_events WHERE user_id = ? AND status = 'dismissed'",
            (user_id,),
        ).fetchall()
    }
    act_counts = dict(
        con.execute(
            "SELECT activity_type, COUNT(*) FROM user_activity_logs WHERE user_id = ? GROUP BY activity_type",
            (user_id,),
        ).fetchall()
    )
    saved_count = con.execute(
        "SELECT COUNT(*) FROM saved_terminology WHERE user_id = ?",
        (user_id,),
    ).fetchone()[0]
    con.close()

    total_actions = sum(act_counts.values())
    candidates: List[Dict[str, Any]] = []

    # 1. Incomplete profile check
    if not reg_id or not hosp:
        candidates.append({
            "key": "complete_profile",
            "priority": 100,
            "badge": "Profile Setup",
            "title": "Complete Your Clinical Profile",
            "message": "Add your medical registration ID and clinical facility so FHIR Condition exports reflect verified practitioner metadata.",
            "action_label": "Complete Profile →",
            "action_view": "profile",
        })

    # 2. New user onboarding
    if total_actions < 3:
        candidates.append({
            "key": "onboarding_mapping_start",
            "priority": 95,
            "badge": "Getting Started",
            "title": "Start with Terminology Mapping",
            "message": "Search 7,358 NAMASTE concepts and bridge them to WHO ICD-11 TM2 & FHIR R4 in two clicks.",
            "action_label": "Open Terminology Search →",
            "action_view": "search",
        })

    # 3. Context-aware recommendation based on current view
    if current_view in ("search", "dual-coding"):
        candidates.append({
            "key": "ctx_explain_mapping_ai",
            "priority": 90,
            "badge": "Mapping Tip",
            "title": "Inspect Crosswalks with AI Explanations",
            "message": "Click 'Explain this mapping with AI' on any search or dual-coding result to compare traditional vs ICD-11 TM2 semantics.",
            "action_label": "Launch AI Assistant →",
            "action_view": "ai-assistant",
        })
    elif current_view == "fhir-gen":
        candidates.append({
            "key": "ctx_fhir_patient_link",
            "priority": 88,
            "badge": "ABDM Workflow",
            "title": "Attach Dual-Coded Records to Patients",
            "message": "Record consultations in Patient Management to export complete ABDM FHIR Bundles.",
            "action_label": "Open Patient Management →",
            "action_view": "patients",
        })
    elif current_view == "patients":
        candidates.append({
            "key": "ctx_patient_bundle_export",
            "priority": 85,
            "badge": "Interoperability",
            "title": "Export ABDM FHIR R4 Bundles",
            "message": "Open any patient dossier to generate downloadable NRCES-compliant FHIR Bundles.",
            "action_label": "Learn FHIR R4 →",
            "action_view": "learning-centre",
        })

    # 4. Repeated usage -> advanced feature recommendation
    if act_counts.get("terminology_search", 0) >= 3 and act_counts.get("dual_coding", 0) == 0:
        candidates.append({
            "key": "adv_try_dual_coding",
            "priority": 82,
            "badge": "Next Step",
            "title": "Try Dual Coding & FHIR Generation",
            "message": "You have searched several concepts — convert any term into a validated NAMASTE + ICD-11 TM2 FHIR Condition.",
            "action_label": "Open Dual Coding →",
            "action_view": "dual-coding",
        })

    if act_counts.get("terminology_search", 0) >= 2 and saved_count == 0:
        candidates.append({
            "key": "adv_bookmark_terms",
            "priority": 75,
            "badge": "Productivity",
            "title": "Bookmark Frequent Morbidity Codes",
            "message": "Save frequently referenced NAMASTE codes to your Activity Centre for quick clinical recall.",
            "action_label": "Browse Terminology →",
            "action_view": "search",
        })

    # 5. Role-specific recommendation
    if role == "researcher":
        candidates.append({
            "key": "role_researcher_learning",
            "priority": 70,
            "badge": "Research Guide",
            "title": "Explore WHO ICD-11 Chapter 26 Crosswalk Rules",
            "message": "Review equivalence relationships (Equivalent, Narrower, Related) in the Learning Centre.",
            "action_label": "Open Learning Centre →",
            "action_view": "learning-centre",
        })
    elif role == "admin":
        candidates.append({
            "key": "role_admin_governance",
            "priority": 68,
            "badge": "Governance",
            "title": "Review Pending Mapping Verifications",
            "message": "Use the Creator / Admin Portal to inspect AI telemetry and approve clinical crosswalks.",
            "action_label": "Explore AI Assistant →",
            "action_view": "ai-assistant",
        })
    else:
        candidates.append({
            "key": "role_clinician_tutor",
            "priority": 65,
            "badge": "AI Learning Mode",
            "title": "Ask the AI Clinical Terminology Tutor",
            "message": "Ask follow-up questions about Ayurveda, Siddha, Unani concepts, or HL7 FHIR R4 Condition structure.",
            "action_label": "Open AI Assistant →",
            "action_view": "ai-assistant",
        })

    visible = [c for c in candidates if c["key"] not in dismissed]
    visible.sort(key=lambda x: x["priority"], reverse=True)
    return visible[:3]


def dismiss_user_recommendation(user_id: str, rec_key: str) -> Dict[str, Any]:
    ensure_assistant_tables()
    now_iso = datetime.now(timezone.utc).isoformat()
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT INTO recommendation_events (user_id, rec_key, status, created_at) VALUES (?, ?, 'dismissed', ?)",
        (user_id, rec_key.strip()[:80], now_iso),
    )
    con.commit()
    con.close()
    mirror_document_to_atlas("recommendation_events", {
        "user_id": user_id,
        "rec_key": rec_key.strip()[:80],
        "status": "dismissed",
        "created_at": now_iso,
    })
    return {"status": "success", "rec_key": rec_key, "dismissed_at": now_iso}
