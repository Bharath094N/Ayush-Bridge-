"""
AYUSHBridge MongoDB Access & AI Document Service
Manages dedicated document storage for:
1. 'access_emails' - User credentials, onboarding invites, password reset tokens, security login alerts.
2. 'ai_assistant_chats' - Clinical assistant conversational turns, grounded concepts, latency metrics.

Supports dual-mode execution:
- Direct PyMongo driver when MongoDB server (port 27017) is active.
- Resilient local JSON document store ('data/mongodb_store.json') as zero-downtime fallback cache.
"""

import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from typing import Dict, Any, List, Optional

logger = logging.getLogger("ayushbridge.mongodb_service")
from backend.data.mongodb_client import (
    get_mongodb_url,
    get_mongodb_connection_info,
    mask_mongodb_url,
    test_mongodb_socket_reachability
)

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data")
FALLBACK_FILE = os.path.join(DATA_DIR, "mongodb_store.json")
MONGO_DB_NAME = os.environ.get("MONGODB_DB_NAME", "ayushbridge_access_ai_db")

_store_lock = threading.Lock()
_MONGO_COOLDOWN_UNTIL = 0.0
_MONGO_COOLDOWN_SECONDS = 30.0
_RESET_TOK_RE = re.compile(r"\brst-[0-9a-f]{16,}\b")


@lru_cache(maxsize=4)
def _cached_pymongo_client(url: str):
    import pymongo
    return pymongo.MongoClient(
        url,
        serverSelectionTimeoutMS=800,
        connectTimeoutMS=800,
        socketTimeoutMS=1500,
        appname="AYUSHBridge",
    )


def _get_live_db():
    global _MONGO_COOLDOWN_UNTIL
    now = time.monotonic()
    if now < _MONGO_COOLDOWN_UNTIL:
        return None
    url = get_mongodb_url()
    reach = test_mongodb_socket_reachability(timeout=0.35)
    if not reach.get("connected"):
        _MONGO_COOLDOWN_UNTIL = now + _MONGO_COOLDOWN_SECONDS
        return None
    try:
        client = _cached_pymongo_client(url)
        return client[MONGO_DB_NAME]
    except Exception:
        _MONGO_COOLDOWN_UNTIL = now + _MONGO_COOLDOWN_SECONDS
        return None


def _redact_tokens_for_disk(doc: Dict[str, Any]) -> Dict[str, Any]:
    copy_doc = dict(doc)
    if isinstance(copy_doc.get("body_text"), str):
        copy_doc["body_text"] = _RESET_TOK_RE.sub("[REDACTED-TOKEN]", copy_doc["body_text"])
    return copy_doc


# ---------------------------------------------------------------------------
# Fallback JSON Document Store Helpers
# ---------------------------------------------------------------------------

def _load_fallback_store() -> Dict[str, Any]:
    with _store_lock:
        if not os.path.exists(FALLBACK_FILE):
            initial = {
                "database": MONGO_DB_NAME,
                "access_emails": _get_initial_sample_emails(),
                "ai_assistant_chats": _get_initial_sample_chats(),
                "updated_at": datetime.now(timezone.utc).isoformat()
            }
            _save_fallback_store_unlocked(initial)
            return initial
        try:
            with open(FALLBACK_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {"database": MONGO_DB_NAME, "access_emails": [], "ai_assistant_chats": [], "updated_at": datetime.now(timezone.utc).isoformat()}


def _save_fallback_store_unlocked(data: Dict[str, Any]) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    with open(FALLBACK_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _save_fallback_store(data: Dict[str, Any]):
    with _store_lock:
        _save_fallback_store_unlocked(data)


def _get_initial_sample_emails() -> List[Dict[str, Any]]:
    return [
        {
            "_id": "eml-2026-0001",
            "email_id": "eml-2026-0001",
            "email_type": "welcome_access",
            "recipient_email": "a.sharma@ayushbridge.org",
            "recipient_name": "Dr. Amit Sharma",
            "recipient_role": "ayush_practitioner",
            "subject": "AYUSHBridge Access Granted - Clinical Vaidya Workspace",
            "body_text": "Welcome Dr. Amit Sharma. Your AYUSHBridge clinician account has been provisioned with Ayurveda NAMASTE and ICD-11 TM2 dual-coding privileges.",
            "status": "delivered",
            "facility_name": "All India Institute of Ayurveda (AIIA), New Delhi",
            "metadata": {
                "system": "Ayurveda",
                "abdm_facility_id": "IN-DEL-AIIA-01",
                "ip_address": "127.0.0.1",
                "delivery_channel": "SMTP/MongoDB_Audit"
            },
            "created_at": "2026-11-20T10:00:00Z"
        },
        {
            "_id": "eml-2026-0002",
            "email_id": "eml-2026-0002",
            "email_type": "welcome_access",
            "recipient_email": "admin@ayushbridge.org",
            "recipient_name": "System Administrator",
            "recipient_role": "admin",
            "subject": "AYUSHBridge Platform Governance Access Credentials",
            "body_text": "SuperAdmin access activated with database inspection, AI telemetry monitoring, and mapping governance privileges.",
            "status": "delivered",
            "facility_name": "Ministry of AYUSH Informatics Directorate",
            "metadata": {
                "system": "National AYUSH Grid",
                "abdm_facility_id": "IN-MOHFW-AYUSH-GOV",
                "ip_address": "127.0.0.1",
                "delivery_channel": "SMTP/MongoDB_Audit"
            },
            "created_at": "2026-11-20T10:05:00Z"
        },
        {
            "_id": "eml-2026-0003",
            "email_id": "eml-2026-0003",
            "email_type": "password_reset",
            "recipient_email": "k.swaminathan@ayushbridge.org",
            "recipient_name": "Prof. K. Swaminathan",
            "recipient_role": "terminology_expert",
            "subject": "AYUSHBridge Security: One-Time Password Reset Token",
            "body_text": "A password reset request was initiated. Verification token: rst-7f89b12a9c334d.",
            "status": "delivered",
            "facility_name": "National Institute of Siddha (NIS), Chennai",
            "metadata": {
                "token_id": "rst-7f89b12a9c334d",
                "expires_hours": 2,
                "ip_address": "127.0.0.1"
            },
            "created_at": "2026-11-20T14:30:00Z"
        }
    ]


def _get_initial_sample_chats() -> List[Dict[str, Any]]:
    return [
        {
            "_id": "ai-turn-0001",
            "interaction_id": "ai-turn-0001",
            "session_id": "sess-default-01",
            "user_id": "usr-001",
            "user_name": "Dr. Amit Sharma",
            "user_role": "ayush_practitioner",
            "question": "Explain Amavata in Ayurveda and its corresponding TM2 code.",
            "response": "Amavata is an Ayurvedic clinical entity characterized by the simultaneous vitiation of Vata dosha and accumulation of Ama (metabolic toxins) in the sandhi (joints). In WHO ICD-11 Chapter 26 (Traditional Medicine Module 2), it maps directly to TM2 code 'TM2-AYU-0452'.",
            "grounding_status": "success",
            "retrieval_algorithm": "hybrid_fts5_trigram",
            "response_time_ms": 4.2,
            "retrieved_concepts": [
                {
                    "namaste_code": "AYU-MOR-0452",
                    "namaste_display": "Amavata",
                    "native_script": "आमवात",
                    "system": "Ayurveda",
                    "icd11_tm2_code": "TM2-AYU-0452",
                    "icd11_tm2_display": "Amavata [Ayurveda]",
                    "biomedical_code": "FA20",
                    "biomedical_display": "Rheumatoid arthritis",
                    "confidence": 0.98,
                    "match_strategy": "exact_code"
                }
            ],
            "created_at": "2026-11-20T11:15:00Z"
        },
        {
            "_id": "ai-turn-0002",
            "interaction_id": "ai-turn-0002",
            "session_id": "sess-default-01",
            "user_id": "usr-001",
            "user_name": "Dr. Amit Sharma",
            "user_role": "ayush_practitioner",
            "question": "What is the TM2 code for Shaqiqa in Unani?",
            "response": "In Unani Medicine, Shaqiqa (شقیقہ) represents unilateral paroxysmal hemicrania (migraine). In WHO ICD-11 TM2, it corresponds to concept code 'TM2-UNA-0112' and crosswalks to biomedical ICD-11 MMS '8A80' (Migraine).",
            "grounding_status": "success",
            "retrieval_algorithm": "exact_code",
            "response_time_ms": 3.8,
            "retrieved_concepts": [
                {
                    "namaste_code": "UNA-MOR-0112",
                    "namaste_display": "Shaqiqa",
                    "native_script": "شقیقہ",
                    "system": "Unani",
                    "icd11_tm2_code": "TM2-UNA-0112",
                    "icd11_tm2_display": "Shaqiqa [Unani]",
                    "biomedical_code": "8A80",
                    "biomedical_display": "Migraine",
                    "confidence": 1.0,
                    "match_strategy": "exact_code"
                }
            ],
            "created_at": "2026-11-20T11:18:00Z"
        }
    ]


# ---------------------------------------------------------------------------
# MongoDB Document Service Operations
# ---------------------------------------------------------------------------

def save_access_email(
    email_type: str,
    recipient_email: str,
    recipient_name: str,
    recipient_role: str,
    subject: str,
    body_text: str,
    facility_name: str = "Healthcare Facility",
    metadata: Optional[Dict[str, Any]] = None,
    status: str = "delivered"
) -> Dict[str, Any]:
    """
    Saves an access mail record to MongoDB collection 'access_emails'.
    Falls back gracefully to local JSON document cache if MongoDB driver is uninstalled.
    """
    email_id = f"eml-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    doc = {
        "_id": email_id,
        "email_id": email_id,
        "email_type": email_type,
        "recipient_email": recipient_email.strip().lower(),
        "recipient_name": recipient_name.strip(),
        "recipient_role": recipient_role.strip(),
        "subject": subject.strip(),
        "body_text": body_text.strip(),
        "status": status,
        "facility_name": facility_name.strip(),
        "metadata": metadata or {},
        "created_at": now_iso
    }

    db = _get_live_db()
    if db is not None:
        try:
            db.access_emails.replace_one({"_id": email_id}, doc.copy(), upsert=True)
        except Exception as exc:
            logger.warning("MongoDB save_access_email failed (%s): %s", email_id, exc)

    # Mirror to local persistent store with reset tokens redacted
    with _store_lock:
        if not os.path.exists(FALLBACK_FILE):
            store = {
                "database": MONGO_DB_NAME,
                "access_emails": _get_initial_sample_emails(),
                "ai_assistant_chats": _get_initial_sample_chats(),
            }
        else:
            try:
                with open(FALLBACK_FILE, "r", encoding="utf-8") as f:
                    store = json.load(f)
            except Exception:
                store = {"database": MONGO_DB_NAME, "access_emails": [], "ai_assistant_chats": []}
        store.setdefault("access_emails", []).insert(0, _redact_tokens_for_disk(doc))
        store["access_emails"] = store["access_emails"][:200]
        _save_fallback_store_unlocked(store)

    return doc


def list_access_emails(
    email_type: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 50,
    page: int = 1
) -> Dict[str, Any]:
    """Retrieve access emails from MongoDB with search and pagination."""
    items = []

    db = _get_live_db()
    if db is not None:
        try:
            query = {}
            if email_type and email_type.strip() and email_type.strip().lower() != "all":
                query["email_type"] = email_type.strip().lower()
            if search and search.strip():
                term = search.strip()
                query["$or"] = [
                    {"recipient_email": {"$regex": term, "$options": "i"}},
                    {"recipient_name": {"$regex": term, "$options": "i"}},
                    {"subject": {"$regex": term, "$options": "i"}}
                ]
            cursor = db.access_emails.find(query).sort("created_at", -1).skip((page - 1) * limit).limit(limit)
            items = list(cursor)
            total = db.access_emails.count_documents(query)
            for it in items:
                it["_id"] = str(it["_id"])
            return {"status": "success", "source": "mongodb_live", "total": total, "page": page, "limit": limit, "emails": items}
        except Exception:
            pass

    # Fallback read from persistent store
    store = _load_fallback_store()
    all_emails = store.get("access_emails", [])
    filtered = all_emails
    if email_type and email_type.strip() and email_type.strip().lower() != "all":
        filtered = [e for e in filtered if e.get("email_type", "").lower() == email_type.strip().lower()]
    if search and search.strip():
        term = search.strip().lower()
        filtered = [
            e for e in filtered 
            if term in e.get("recipient_email", "").lower() 
            or term in e.get("recipient_name", "").lower() 
            or term in e.get("subject", "").lower()
        ]

    total = len(filtered)
    start = (page - 1) * limit
    page_items = filtered[start:start + limit]
    return {"status": "success", "source": "mongodb_store_cache", "total": total, "page": page, "limit": limit, "emails": page_items}


def save_ai_assistant_interaction(
    session_id: str,
    user_id: str,
    user_name: str,
    user_role: str,
    question: str,
    response: str,
    grounding_status: str,
    retrieval_algorithm: str,
    response_time_ms: float,
    retrieved_concepts: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Saves an AI clinical assistant conversation turn into MongoDB 'ai_assistant_chats'.
    """
    interaction_id = f"ai-turn-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    doc = {
        "_id": interaction_id,
        "interaction_id": interaction_id,
        "session_id": session_id,
        "user_id": user_id,
        "user_name": user_name,
        "user_role": user_role,
        "question": question.strip(),
        "response": response.strip(),
        "grounding_status": grounding_status,
        "retrieval_algorithm": retrieval_algorithm,
        "response_time_ms": round(float(response_time_ms), 2),
        "retrieved_concepts": retrieved_concepts or [],
        "created_at": now_iso
    }

    db = _get_live_db()
    if db is not None:
        try:
            db.ai_assistant_chats.replace_one({"_id": interaction_id}, doc.copy(), upsert=True)
        except Exception as exc:
            logger.warning("MongoDB save_ai_assistant_interaction failed (%s): %s", interaction_id, exc)

    # Mirror to local store
    with _store_lock:
        if not os.path.exists(FALLBACK_FILE):
            store = {
                "database": MONGO_DB_NAME,
                "access_emails": _get_initial_sample_emails(),
                "ai_assistant_chats": _get_initial_sample_chats(),
            }
        else:
            try:
                with open(FALLBACK_FILE, "r", encoding="utf-8") as f:
                    store = json.load(f)
            except Exception:
                store = {"database": MONGO_DB_NAME, "access_emails": [], "ai_assistant_chats": []}
        store.setdefault("ai_assistant_chats", []).insert(0, doc)
        store["ai_assistant_chats"] = store["ai_assistant_chats"][:250]
        _save_fallback_store_unlocked(store)

    return doc


def list_ai_assistant_interactions(
    session_id: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 50,
    page: int = 1
) -> Dict[str, Any]:
    """Retrieve AI assistant interactions from MongoDB collection."""
    db = _get_live_db()
    if db is not None:
        try:
            query = {}
            if session_id and session_id.strip():
                query["session_id"] = session_id.strip()
            if search and search.strip():
                term = search.strip()
                query["$or"] = [
                    {"question": {"$regex": term, "$options": "i"}},
                    {"response": {"$regex": term, "$options": "i"}},
                    {"user_name": {"$regex": term, "$options": "i"}}
                ]
            cursor = db.ai_assistant_chats.find(query).sort("created_at", -1).skip((page - 1) * limit).limit(limit)
            items = list(cursor)
            total = db.ai_assistant_chats.count_documents(query)
            for it in items:
                it["_id"] = str(it["_id"])
            return {"status": "success", "source": "mongodb_live", "total": total, "page": page, "limit": limit, "interactions": items}
        except Exception:
            pass

    # Fallback read
    store = _load_fallback_store()
    chats = store.get("ai_assistant_chats", [])
    filtered = chats
    if session_id and session_id.strip():
        filtered = [c for c in filtered if c.get("session_id") == session_id.strip()]
    if search and search.strip():
        term = search.strip().lower()
        filtered = [
            c for c in filtered 
            if term in c.get("question", "").lower() 
            or term in c.get("response", "").lower()
            or term in c.get("user_name", "").lower()
        ]

    total = len(filtered)
    start = (page - 1) * limit
    page_items = filtered[start:start + limit]
    return {"status": "success", "source": "mongodb_store_cache", "total": total, "page": page, "limit": limit, "interactions": page_items}


def get_mongodb_full_stats() -> Dict[str, Any]:
    """Returns database telemetry and document counts across collections."""
    reachability = test_mongodb_socket_reachability(timeout=0.4)
    info = get_mongodb_connection_info()

    store = _load_fallback_store()
    cached_emails_count = len(store.get("access_emails", []))
    cached_chats_count = len(store.get("ai_assistant_chats", []))

    live_emails_count = cached_emails_count
    live_chats_count = cached_chats_count
    source = "mongodb_store_cache"

    if reachability["connected"]:
        db = _get_live_db()
        if db is not None:
            try:
                live_emails_count = db.access_emails.count_documents({})
                live_chats_count = db.ai_assistant_chats.count_documents({})
                source = "mongodb_live"
            except Exception:
                pass

    return {
        "status": "success",
        "database_name": MONGO_DB_NAME,
        "connection_url": mask_mongodb_url(info["url"]),
        "host": info["host"],
        "port": info["port"],
        "connected": reachability["connected"],
        "source": source,
        "collections": {
            "access_emails": {
                "count": live_emails_count,
                "description": "User access credentials, verification notices, password reset tokens"
            },
            "ai_assistant_chats": {
                "count": live_chats_count,
                "description": "Clinical assistant turns, grounded NAMASTE/TM2 concepts, latency metrics"
            }
        }
    }
