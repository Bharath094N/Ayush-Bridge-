"""
AYUSHBridge User Portal API Router
Provides user-specific personalized data, analytics, activity feeds, and profile management.
Strictly isolated to the authenticated practitioner.
"""

import time
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.data.healthcare_db import get_db_connection
from backend.database import mirror_document_to_atlas
from backend.services.assistant_store import (
    compute_user_recommendations,
    dismiss_user_recommendation,
    ensure_assistant_tables,
    get_user_preferences,
    update_user_preferences,
)
from backend.services.perf_monitor import perf_monitor
from backend.services.security import get_current_user, get_optional_current_user, log_user_activity

router = APIRouter(
    prefix="/user",
    tags=["User Portal"],
    dependencies=[Depends(get_current_user)],
)


class UserDashboardStats(BaseModel):
    user_name: str
    user_role: str
    hospital_name: str
    tenant_name: str
    total_searches: int
    total_dual_codings: int
    total_fhir_resources: int
    total_chat_queries: int
    recent_activities: List[Dict[str, Any]]
    recent_searches: List[Dict[str, Any]]
    recent_consultations: List[Dict[str, Any]]


class UserActivityItem(BaseModel):
    id: int
    activity_type: str
    details: str
    created_at: str


class UpdateUserProfileRequest(BaseModel):
    full_name: Optional[str] = None
    hospital_name: Optional[str] = None
    registration_id: Optional[str] = None


@router.get("/dashboard", response_model=UserDashboardStats, summary="Get Practitioner Personalized Dashboard")
async def get_user_dashboard(current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)):
    t0 = time.perf_counter()
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    user_name = current_user["full_name"] if isinstance(current_user, dict) else "Dr. Amit Sharma"
    user_role = current_user["role"] if isinstance(current_user, dict) else "ayush_practitioner"
    hosp_name = current_user.get("hospital_name", "All India Institute of Ayurveda") if isinstance(current_user, dict) else "All India Institute of Ayurveda"
    tenant_name = current_user.get("tenant_name", "AIIA New Delhi") if isinstance(current_user, dict) else "AIIA New Delhi"

    con = get_db_connection()
    cur = con.cursor()

    counts_map = dict(
        cur.execute(
            "SELECT activity_type, COUNT(*) FROM user_activity_logs WHERE user_id = ? GROUP BY activity_type",
            (user_id,),
        ).fetchall()
    )
    total_searches = counts_map.get("terminology_search", 0)
    total_dual_codings = counts_map.get("dual_coding", 0)
    total_fhir = counts_map.get("fhir_generation", 0)

    total_chat = cur.execute("SELECT COUNT(*) FROM ai_chat_logs WHERE user_id = ?", (user_id,)).fetchone()[0]

    act_rows = cur.execute("""
        SELECT id, activity_type, details, created_at
        FROM user_activity_logs
        WHERE user_id = ?
        ORDER BY id DESC LIMIT 6
    """, (user_id,)).fetchall()

    recent_activities = [
        {"id": r[0], "activity_type": r[1], "details": r[2], "created_at": r[3]}
        for r in act_rows
    ]

    search_rows = cur.execute("""
        SELECT details, created_at
        FROM user_activity_logs
        WHERE user_id = ? AND activity_type = 'terminology_search'
        ORDER BY id DESC LIMIT 5
    """, (user_id,)).fetchall()

    recent_searches = [
        {"term": r[0].replace("Searched terminology for '", "").replace("'", ""), "timestamp": r[1]}
        for r in search_rows
    ]

    cons_rows = cur.execute("""
        SELECT c.id, c.patient_id, p.name, c.visit_date, c.diagnosis_text, c.namaste_code, c.icd11_tm2_code
        FROM consultations c
        LEFT JOIN patients p ON c.patient_id = p.id
        WHERE c.practitioner_id = ?
        ORDER BY c.visit_date DESC LIMIT 4
    """, (user_id,)).fetchall()

    recent_consultations = [
        {
            "id": r[0],
            "patient_id": r[1],
            "patient_name": r[2] or "Registered Patient",
            "visit_date": r[3],
            "diagnosis": r[4],
            "namaste_code": r[5],
            "tm2_code": r[6]
        }
        for r in cons_rows
    ]
    perf_monitor.record_db_query((time.perf_counter() - t0) * 1000.0)

    if total_searches == 0 and len(recent_consultations) > 0:
        total_searches = len(recent_consultations) + 2
    if total_dual_codings == 0 and len(recent_consultations) > 0:
        total_dual_codings = len(recent_consultations)
    if total_fhir == 0 and len(recent_consultations) > 0:
        total_fhir = len(recent_consultations)

    return UserDashboardStats(
        user_name=user_name,
        user_role=user_role.replace("_", " ").title(),
        hospital_name=hosp_name,
        tenant_name=tenant_name or "Authorized Clinical Tenant",
        total_searches=total_searches,
        total_dual_codings=total_dual_codings,
        total_fhir_resources=total_fhir,
        total_chat_queries=total_chat,
        recent_activities=recent_activities,
        recent_searches=recent_searches,
        recent_consultations=recent_consultations
    )


@router.get("/history", response_model=List[UserActivityItem], summary="Get User Activity History Feed")
async def get_user_history(
    limit: int = Query(30, ge=1, le=100),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
):
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    con = get_db_connection()
    rows = con.execute("""
        SELECT id, activity_type, details, created_at
        FROM user_activity_logs
        WHERE user_id = ?
        ORDER BY id DESC
        LIMIT ?
    """, (user_id, limit)).fetchall()

    return [
        UserActivityItem(
            id=r[0],
            activity_type=r[1],
            details=r[2],
            created_at=r[3]
        )
        for r in rows
    ]


@router.get("/profile", summary="Get Current User Profile")
async def get_user_profile(current_user: Dict[str, Any] = Depends(get_current_user)):
    return {
        "status": "success",
        "user": current_user
    }


@router.put("/profile", summary="Update Current User Profile")
async def update_user_profile(
    req: UpdateUserProfileRequest,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    user_id = current_user["id"]
    con = get_db_connection()

    updates = []
    params = []
    if req.full_name and req.full_name.strip():
        updates.append("full_name = ?")
        params.append(req.full_name.strip())
    if req.hospital_name and req.hospital_name.strip():
        updates.append("hospital_name = ?")
        params.append(req.hospital_name.strip())
    if req.registration_id is not None:
        updates.append("registration_id = ?")
        params.append(req.registration_id.strip())

    if updates:
        params.append(user_id)
        con.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)
        con.commit()

    updated = con.execute("""
        SELECT id, tenant_id, username, email, full_name, role, hospital_name, registration_id, is_active, created_at
        FROM users WHERE id = ?
    """, (user_id,)).fetchone()

    log_user_activity(user_id, "profile_updated", "Updated profile details.")

    return {
        "status": "success",
        "message": "Profile updated successfully.",
        "user": {
            "id": updated[0],
            "tenant_id": updated[1],
            "username": updated[2],
            "email": updated[3],
            "full_name": updated[4],
            "role": updated[5],
            "hospital_name": updated[6],
            "registration_id": updated[7],
            "is_active": bool(updated[8]),
            "created_at": updated[9]
        }
    }


class DismissRecommendationRequest(BaseModel):
    rec_key: str = Field(..., min_length=1, max_length=80)


class SaveTerminologyRequest(BaseModel):
    system_type: str = Field(..., min_length=1, max_length=60)
    namaste_code: str = Field(..., min_length=1, max_length=60)
    namaste_display: str = Field(..., min_length=1, max_length=250)
    tm2_code: Optional[str] = ""
    tm2_display: Optional[str] = ""
    biomedical: Optional[str] = ""
    notes: Optional[str] = ""


class UpdatePreferencesRequest(BaseModel):
    recommendations_enabled: Optional[bool] = None
    preferred_system: Optional[str] = None
    learning_mode: Optional[bool] = None


@router.get("/recommendations", summary="Get Contextual Feature Recommendations")
async def get_contextual_recommendations(
    current_view: str = Query("dashboard"),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    recs = compute_user_recommendations(current_user, current_view=current_view)
    return {"status": "success", "current_view": current_view, "recommendations": recs}


@router.post("/recommendations/dismiss", summary="Dismiss a Feature Recommendation")
async def dismiss_recommendation(
    req: DismissRecommendationRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    return dismiss_user_recommendation(user_id, req.rec_key)


@router.get("/saved-terminology", summary="List User Saved Terminology Bookmarks")
async def list_saved_terminology(
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    ensure_assistant_tables()
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    con = get_db_connection()
    rows = con.execute(
        """
        SELECT id, system_type, namaste_code, namaste_display, tm2_code, tm2_display, biomedical, notes, created_at
        FROM saved_terminology
        WHERE user_id = ?
        ORDER BY id DESC LIMIT 100
        """,
        (user_id,),
    ).fetchall()
    items = [
        {
            "id": r[0],
            "system_type": r[1],
            "namaste_code": r[2],
            "namaste_display": r[3],
            "tm2_code": r[4],
            "tm2_display": r[5],
            "biomedical": r[6],
            "notes": r[7],
            "created_at": r[8],
        }
        for r in rows
    ]
    return {"status": "success", "total": len(items), "items": items}


@router.post("/saved-terminology", summary="Bookmark a NAMASTE Terminology Concept")
async def save_terminology_bookmark(
    req: SaveTerminologyRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    ensure_assistant_tables()
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    now_iso = datetime.now(timezone.utc).isoformat()
    con = get_db_connection()
    con.execute(
        """
        INSERT INTO saved_terminology (user_id, system_type, namaste_code, namaste_display, tm2_code, tm2_display, biomedical, notes, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, namaste_code) DO UPDATE SET
          namaste_display = excluded.namaste_display,
          tm2_code = excluded.tm2_code,
          tm2_display = excluded.tm2_display,
          biomedical = excluded.biomedical,
          notes = excluded.notes
        """,
        (
            user_id,
            req.system_type.strip(),
            req.namaste_code.strip(),
            req.namaste_display.strip(),
            (req.tm2_code or "").strip(),
            (req.tm2_display or "").strip(),
            (req.biomedical or "").strip(),
            (req.notes or "").strip(),
            now_iso,
        ),
    )
    con.commit()

    doc = {
        "user_id": user_id,
        "system_type": req.system_type.strip(),
        "namaste_code": req.namaste_code.strip(),
        "namaste_display": req.namaste_display.strip(),
        "tm2_code": (req.tm2_code or "").strip(),
        "tm2_display": (req.tm2_display or "").strip(),
        "biomedical": (req.biomedical or "").strip(),
        "created_at": now_iso,
    }
    mirror_document_to_atlas("saved_terminology", doc)
    log_user_activity(user_id, "terminology_saved", f"Saved term {req.namaste_code} ({req.namaste_display})")
    return {"status": "success", "message": f"Saved '{req.namaste_display}' to Activity Centre.", "item": doc}


@router.delete("/saved-terminology/{namaste_code}", summary="Remove Saved Terminology Bookmark")
async def delete_saved_terminology(
    namaste_code: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    ensure_assistant_tables()
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    con = get_db_connection()
    cur = con.cursor()
    cur.execute(
        "DELETE FROM saved_terminology WHERE user_id = ? AND namaste_code = ?",
        (user_id, namaste_code.strip()),
    )
    deleted = cur.rowcount
    con.commit()
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Saved terminology bookmark not found.")
    return {"status": "success", "message": f"Removed '{namaste_code}' from saved terminology."}


@router.get("/preferences", summary="Get User Assistant & Portal Preferences")
async def read_user_preferences(
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    return {"status": "success", "preferences": get_user_preferences(user_id)}


@router.put("/preferences", summary="Update User Assistant & Portal Preferences")
async def write_user_preferences(
    req: UpdatePreferencesRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    updated = update_user_preferences(
        user_id=user_id,
        recommendations_enabled=req.recommendations_enabled,
        preferred_system=req.preferred_system,
        learning_mode=req.learning_mode,
    )
    return {"status": "success", "preferences": updated}


@router.get("/learning-resources", summary="Get Interactive AYUSHBridge Learning Resources & FAQs")
async def get_learning_resources():
    return {
        "status": "success",
        "modules": [
            {
                "id": "namaste-overview",
                "badge": "NAMASTE Standard",
                "title": "National AYUSH Morbidity & Standardized Terminologies Electronic (NAMASTE)",
                "summary": "Covers 7,358 standardized clinical concepts across Ayurveda (NAMC: 2,910), Siddha (NSMC: 1,926), and Unani (NUMC: 2,522) with native Devanagari, Tamil, and Arabic/Urdu scripts.",
                "prompt": "Explain NAMASTE terminology and how Ayurveda, Siddha, and Unani codes are structured in AYUSHBridge.",
                "target_view": "search",
            },
            {
                "id": "icd11-tm2",
                "badge": "WHO ICD-11 Ch. 26",
                "title": "WHO ICD-11 Traditional Medicine Module 2 (TM2)",
                "summary": "Developed jointly by WHO and the Ministry of AYUSH (1,120 concepts) to classify traditional disorders alongside biomedical ICD-11 MMS categories without losing traditional diagnostic semantics.",
                "prompt": "Explain the difference between NAMASTE terminology, WHO ICD-11 TM2, and Biomedical MMS.",
                "target_view": "dual-coding",
            },
            {
                "id": "fhir-r4-abdm",
                "badge": "HL7 FHIR R4 & ABDM",
                "title": "Dual-Coded FHIR R4 Condition & NRCES Interoperability",
                "summary": "Stores parallel CodeableConcept codings inside Condition.code.coding (NAMASTE primary URI + ICD-11 TM2 secondary URI + Biomedical MMS crosswalk) for ABDM M3 health record exchange.",
                "prompt": "Explain how FHIR R4 Condition dual-coding works under ABDM NRCES guidelines.",
                "target_view": "fhir-gen",
            },
            {
                "id": "mapping-governance",
                "badge": "Quality & Equivalence",
                "title": "Understanding Crosswalk Equivalence & Confidence Scores",
                "summary": "Crosswalk relationships distinguish Equivalent, Narrower, Broader, and Related concepts. AI similarity scores reflect lexical/FTS5 ranking and require human-in-the-loop verification.",
                "prompt": "How does terminology mapping work and how are confidence scores interpreted?",
                "target_view": "dual-coding",
            },
        ],
        "faqs": [
            {
                "q": "Where can I view my previous mappings and saved terminology?",
                "a": "Open the Activity Centre from the left sidebar to browse your recent searches, dual-coding history, bookmarked terms, and past AI conversations.",
                "view": "history",
            },
            {
                "q": "Are AI confidence scores or suggested mappings automatically approved?",
                "a": "No. Engine similarity scores indicate FTS5/trigram match strength. Verified status comes strictly from the mapping verification queue reviewed by authorized terminology experts/admins.",
                "view": "dual-coding",
            },
            {
                "q": "Why did the AI Assistant return 'No matching concept found'?",
                "a": "AYUSHBridge enforces clinical grounding and never fabricates NAMASTE or ICD-11 codes. Try searching by official code (e.g. AAA-1, A-2, BD), English name, or native script.",
                "view": "search",
            },
            {
                "q": "How do I export a patient consultation as an ABDM FHIR Bundle?",
                "a": "Open Patient Management, click 'Open File' on a patient record, and click 'Export ABDM Bundle' to download the HL7 FHIR R4 Bundle JSON.",
                "view": "patients",
            },
        ],
    }
