"""
AYUSHBridge 2.0 Patient Health Companion & Shared Clinical Portal Router.

Endpoints under `/api/v1/patient-portal`:
- Personal Patient Dashboard (`GET /dashboard`)
- AI Skin & Rash Analyzer (`POST /skin-assessments`, `GET /skin-assessments`,
  `GET /skin-assessments/{id}/image/{image_id}`, `POST /skin-assessments/{id}/share`)
- Interactive Body Map & Symptom Checker (`GET /body-map-catalog`, `POST /symptom-assessments`,
  `GET /symptom-assessments`, `POST /symptom-assessments/{id}/share`)
- Personal AI Health Assistant (`POST /health-chat`)
- Medical Report Analyzer (`POST /reports/analyze`, `GET /reports`, `GET /reports/{doc_id}`)
- Health Tracking CRUD (`GET/POST/DELETE /measurements`, `/allergies`, `/medications`,
  `GET /medications/education`)
- Consent, Export & Account Deletion (`GET/PUT /consents`, `GET /export-my-data`,
  `DELETE /delete-my-account`)
- Find a Doctor, Appointments & Health Reminders (`GET /doctors`, `GET/POST/PATCH /appointments`,
  `GET/POST/PATCH/DELETE /reminders`)
- Doctor-Ready Summary (`POST /doctor-summaries`, `GET /doctor-summaries`)
- Authorized Clinician Shared-Record Portal (`GET /doctor/shared-records`,
  `POST /doctor/skin-assessments/{id}/review`, `POST /doctor/symptom-assessments/{id}/review`)
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from backend.config import settings
from backend.data.healthcare_db import ensure_runtime_schema, get_db_connection
from backend.services.assistant_store import sanitize_ai_text
from backend.services.crypto_vault import decrypt_field, encrypt_field
from backend.services.document_reader import (
    get_document_by_id,
    list_documents,
    save_and_process_document,
)
from backend.services.patient_health_ai_service import (
    BODY_MAP_REGIONS,
    COMMON_SYMPTOM_CATALOG,
    SUPPORTED_LANGUAGES,
    assess_patient_symptoms,
    compile_doctor_ready_summary,
    generate_structured_health_reply,
    lookup_medication_education,
)
from backend.services.report_analyzer_service import analyze_uploaded_medical_report
from backend.services.security import get_current_user, log_audit_event, require_roles
from backend.services.skin_vision_service import (
    SKIN_UPLOAD_DIR,
    get_vision_provider_status,
    run_skin_rash_assessment,
)

router = APIRouter(prefix="/patient-portal", tags=["Patient Health Companion 2.0"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _actor_name(current_user: Dict[str, Any]) -> str:
    return (
        current_user.get("full_name")
        or current_user.get("name")
        or current_user.get("username")
        or "User"
    )


def _resolve_or_create_patient_id(con, current_user: Dict[str, Any]) -> str:
    """Return the linked patient record ID for the signed-in user, creating one if needed."""
    uid = current_user["id"]
    row = con.execute(
        "SELECT id FROM patients WHERE owner_user_id = ? AND COALESCE(is_archived, 0) = 0 LIMIT 1",
        (uid,),
    ).fetchone()
    if row:
        return row[0]

    pid = f"pat-{uuid.uuid4().hex[:8]}"
    now = _now_iso()
    placeholder_abha = f"ABHA-SELF-{uuid.uuid4().hex[:8].upper()}"
    con.execute(
        """
        INSERT INTO patients (
            id, tenant_id, abha_id, name, age, gender, contact, created_at, owner_user_id, is_archived
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            pid,
            current_user.get("tenant_id") or "ten-community",
            encrypt_field(placeholder_abha),
            _actor_name(current_user),
            0,
            "unknown",
            "",
            now,
            uid,
        ),
    )
    for ctype, default_val in (("ai_assessment", 1), ("external_vision", 0), ("doctor_sharing", 0)):
        con.execute(
            """
            INSERT OR IGNORE INTO patient_consents (id, user_id, patient_id, consent_type, granted, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (f"con-{uuid.uuid4().hex[:8]}", uid, pid, ctype, default_val, now),
        )
    con.commit()
    return pid


def _get_user_consents(con, user_id: str) -> Dict[str, bool]:
    rows = con.execute(
        "SELECT consent_type, granted FROM patient_consents WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    raw = {r[0]: bool(r[1]) for r in rows}
    return {
        "ai_assessment": raw.get("ai_assessment", raw.get("ai_processing", True)),
        "external_vision": raw.get("external_vision", raw.get("external_vision_ai", False)),
        "doctor_sharing": raw.get("doctor_sharing", raw.get("doctor_record_sharing", False)),
    }


# ---------------------------------------------------------------------------
# Pydantic Models
# ---------------------------------------------------------------------------
class SymptomAssessmentRequest(BaseModel):
    body_regions: List[str] = Field(default_factory=list)
    symptoms: List[str] = Field(default_factory=list)
    duration_text: str = Field(default="", max_length=200)
    severity: str = Field(default="mild", max_length=40)
    frequency: str = Field(default="occasional", max_length=60)
    associated_symptoms: List[str] = Field(default_factory=list)
    history_text: str = Field(default="", max_length=1000)
    medications_text: str = Field(default="", max_length=600)
    allergies_text: str = Field(default="", max_length=600)
    free_text: str = Field(default="", max_length=1000)
    language: str = Field(default="en", max_length=10)


class HealthChatRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)
    language: str = Field(default="en", max_length=10)
    document_ids: List[str] = Field(default_factory=list)
    body_regions: List[str] = Field(default_factory=list)
    include_web_info: bool = True


class MeasurementCreateRequest(BaseModel):
    metric_type: str = Field(..., min_length=2, max_length=50)
    value_numeric: Optional[float] = None
    value_secondary: Optional[float] = None
    value_text: str = Field(default="", max_length=120)
    unit: str = Field(default="", max_length=32)
    notes: str = Field(default="", max_length=400)
    recorded_at: Optional[str] = None


class AllergyCreateRequest(BaseModel):
    allergen: str = Field(..., min_length=1, max_length=150)
    reaction: str = Field(default="", max_length=240)
    severity: str = Field(default="moderate", max_length=40)


class MedicationCreateRequest(BaseModel):
    medication_name: str = Field(..., min_length=1, max_length=160)
    dosage: str = Field(default="", max_length=100)
    frequency: str = Field(default="", max_length=100)
    purpose: str = Field(default="", max_length=200)


class ConsentUpdateRequest(BaseModel):
    ai_assessment: Optional[bool] = None
    external_vision: Optional[bool] = None
    doctor_sharing: Optional[bool] = None
    granted_to_doctor_id: Optional[str] = None


class AppointmentCreateRequest(BaseModel):
    doctor_id: str = Field(..., min_length=2, max_length=80)
    appointment_date: str = Field(..., min_length=4, max_length=64)
    appointment_type: str = Field(default="in_person", max_length=32)
    reason: str = Field(default="", max_length=500)
    shared_summary_id: Optional[str] = None


class AppointmentStatusPatch(BaseModel):
    status: str = Field(..., pattern="^(scheduled|completed|cancelled|rescheduled)$")


class ReminderCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    category: str = Field(default="medication", max_length=40)
    due_at: str = Field(..., min_length=4, max_length=64)
    recurrence: str = Field(default="once", max_length=40)
    notes: str = Field(default="", max_length=300)


class DoctorSummaryRequest(BaseModel):
    doctor_id: Optional[str] = None
    approve_for_sharing: bool = False


class ClinicianReviewRequest(BaseModel):
    notes: str = Field(..., min_length=2, max_length=1500)
    verified_diagnosis_note: Optional[str] = Field(default=None, max_length=300)


class ProfileSettingsUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    hospital: Optional[str] = Field(default=None, max_length=160)
    preferred_language: Optional[str] = Field(default=None, max_length=10)
    age: Optional[int] = Field(default=None, ge=0, le=130)
    gender: Optional[str] = Field(default=None, max_length=30)
    phone: Optional[str] = Field(default=None, max_length=40)
    abha_id: Optional[str] = Field(default=None, max_length=60)


# ---------------------------------------------------------------------------
# 1. Patient Dashboard & Profile
# ---------------------------------------------------------------------------
@router.get("/dashboard")
async def get_patient_dashboard(current_user: Dict[str, Any] = Depends(get_current_user)):
    """Aggregate unified personal health companion dashboard for signed-in patient/user."""
    ensure_runtime_schema()
    con = get_db_connection()
    uid = current_user["id"]
    patient_id = _resolve_or_create_patient_id(con, current_user)
    consents = _get_user_consents(con, uid)

    user_row = con.execute(
        "SELECT id, full_name, email, role, hospital_name, preferred_language, created_at FROM users WHERE id = ?",
        (uid,),
    ).fetchone()
    pat_row = con.execute(
        "SELECT id, abha_id, name, age, gender, contact, created_at FROM patients WHERE id = ?",
        (patient_id,),
    ).fetchone()

    skin_rows = con.execute(
        """
        SELECT id, body_area, duration_text, status, urgency_level, vision_provider,
               shared_with_doctor, doctor_reviewed, doctor_notes, created_at
        FROM skin_assessments WHERE user_id = ? ORDER BY created_at DESC LIMIT 8
        """,
        (uid,),
    ).fetchall()

    symptom_rows = con.execute(
        """
        SELECT id, body_regions_json, symptoms_json, duration_text, severity,
               urgency_level, emergency_flagged, shared_with_doctor, doctor_reviewed, created_at
        FROM symptom_assessments WHERE user_id = ? ORDER BY created_at DESC LIMIT 8
        """,
        (uid,),
    ).fetchall()

    meas_rows = con.execute(
        """
        SELECT id, metric_type, value_numeric, value_secondary, value_text, unit,
               source_type, notes, recorded_at
        FROM health_measurements WHERE user_id = ? ORDER BY recorded_at DESC LIMIT 40
        """,
        (uid,),
    ).fetchall()

    allergy_rows = con.execute(
        "SELECT id, allergen, reaction, severity, source_type, created_at FROM patient_allergies WHERE user_id = ? ORDER BY created_at DESC",
        (uid,),
    ).fetchall()

    med_rows = con.execute(
        "SELECT id, medication_name, dosage, frequency, purpose, is_active, source_type, created_at FROM patient_medications WHERE user_id = ? ORDER BY created_at DESC",
        (uid,),
    ).fetchall()

    appt_rows = con.execute(
        "SELECT id, doctor_id, doctor_name, doctor_specialty, hospital_name, appointment_date, appointment_type, reason, status, created_at FROM appointments WHERE user_id = ? ORDER BY appointment_date ASC LIMIT 10",
        (uid,),
    ).fetchall()

    rem_rows = con.execute(
        "SELECT id, title, category, due_at, recurrence, is_completed, notes FROM health_reminders WHERE user_id = ? ORDER BY is_completed ASC, due_at ASC LIMIT 20",
        (uid,),
    ).fetchall()

    docs = list_documents(
        tenant_id=current_user.get("tenant_id") or "ten-community",
        role=current_user.get("role") or "patient",
        patient_id=patient_id,
        user_id=uid,
        limit=12,
    )

    consult_rows = con.execute(
        """
        SELECT id, practitioner_name, diagnosis_text, namaste_code, namaste_display,
               icd11_tm2_code, icd11_tm2_display, visit_date
        FROM consultations WHERE patient_id = ? ORDER BY visit_date DESC LIMIT 10
        """,
        (patient_id,),
    ).fetchall()

    # Build chronological health timeline separating patient_entered/AI vs clinician_verified
    timeline: List[Dict[str, Any]] = []
    for r in skin_rows:
        timeline.append({
            "id": r[0],
            "kind": "skin_assessment",
            "title": f"Skin & Rash Check ({r[1]})",
            "detail": f"Status: {r[3]} | Urgency: {r[4]}" + (" | Doctor Reviewed" if r[7] else ""),
            "verification": "clinician_reviewed" if r[7] else "ai_preliminary",
            "created_at": r[9],
        })
    for r in symptom_rows:
        syms = json.loads(r[2] or "[]")
        timeline.append({
            "id": r[0],
            "kind": "symptom_assessment",
            "title": "Symptom Assessment (" + (", ".join(syms[:3]) or "General") + ")",
            "detail": f"Severity: {r[4]} | Urgency: {r[5]}",
            "verification": "clinician_reviewed" if r[8] else "ai_preliminary",
            "created_at": r[9],
        })
    for m in meas_rows[:8]:
        val_disp = m[4] or (f"{m[2]}/{m[3]}" if m[3] is not None else f"{m[2]}")
        timeline.append({
            "id": m[0],
            "kind": "measurement",
            "title": f"{m[1].replace('_', ' ').title()}: {val_disp} {m[5]}".strip(),
            "detail": m[7] or "Health log measurement",
            "verification": m[6],
            "created_at": m[8],
        })
    for c in consult_rows:
        timeline.append({
            "id": c[0],
            "kind": "clinical_consultation",
            "title": f"Verified Clinical Consultation ({c[4] or c[3] or 'Review'})",
            "detail": f"Clinician: {c[1]} | TM2: {c[5] or '-'}",
            "verification": "clinician_verified",
            "created_at": c[7],
        })
    timeline.sort(key=lambda x: x.get("created_at") or "", reverse=True)

    return {
        "user": {
            "id": user_row[0],
            "name": user_row[1],
            "email": user_row[2],
            "role": user_row[3],
            "hospital": user_row[4] or "",
            "preferred_language": user_row[5] or "en",
            "created_at": user_row[6],
        } if user_row else current_user,
        "patient_profile": {
            "id": pat_row[0],
            "abha_id": (lambda raw: decrypt_field(raw) if raw else "")(pat_row[1]),
            "full_name": pat_row[2],
            "age": pat_row[3],
            "gender": pat_row[4] or "unknown",
            "phone": pat_row[5] or "",
            "source_type": "patient_entered",
        } if pat_row else None,
        "consents": consents,
        "vision_ai": get_vision_provider_status(),
        "supported_languages": SUPPORTED_LANGUAGES,
        "emergency_helpline": settings.EMERGENCY_HELPLINE,
        "stats": {
            "skin_assessments": len(skin_rows),
            "symptom_assessments": len(symptom_rows),
            "uploaded_reports": len(docs),
            "measurements": len(meas_rows),
            "allergies": len(allergy_rows),
            "active_medications": sum(1 for m in med_rows if m[5]),
            "upcoming_appointments": sum(1 for a in appt_rows if a[8] == "scheduled"),
            "pending_reminders": sum(1 for rem in rem_rows if not rem[5]),
        },
        "recent_skin_assessments": [
            {
                "id": r[0], "body_area": r[1], "duration_text": r[2], "status": r[3],
                "urgency_level": r[4], "vision_provider": r[5],
                "shared_with_doctor": bool(r[6]), "doctor_reviewed": bool(r[7]),
                "doctor_notes": r[8] or "", "created_at": r[9],
            }
            for r in skin_rows
        ],
        "recent_symptom_assessments": [
            {
                "id": r[0],
                "body_regions": json.loads(r[1] or "[]"),
                "symptoms": json.loads(r[2] or "[]"),
                "duration_text": r[3], "severity": r[4], "urgency_level": r[5],
                "emergency_flagged": bool(r[6]), "shared_with_doctor": bool(r[7]),
                "doctor_reviewed": bool(r[8]), "created_at": r[9],
            }
            for r in symptom_rows
        ],
        "measurements": [
            {
                "id": m[0], "metric_type": m[1], "value_numeric": m[2],
                "value_secondary": m[3], "value_text": m[4], "unit": m[5],
                "source_type": m[6], "notes": m[7], "recorded_at": m[8],
            }
            for m in meas_rows
        ],
        "allergies": [
            {
                "id": a[0], "allergen": a[1], "reaction": a[2], "severity": a[3],
                "source_type": a[4], "created_at": a[5],
            }
            for a in allergy_rows
        ],
        "medications": [
            {
                "id": m[0], "medication_name": m[1], "dosage": m[2], "frequency": m[3],
                "purpose": m[4], "is_active": bool(m[5]), "source_type": m[6], "created_at": m[7],
            }
            for m in med_rows
        ],
        "uploaded_reports": docs,
        "clinician_consultations": [
            {
                "id": c[0], "clinician_name": c[1], "symptoms": c[2],
                "namaste_code": c[3], "namaste_display": c[4],
                "icd11_tm2_code": c[5], "icd11_tm2_display": c[6],
                "source_type": "clinician_verified", "created_at": c[7],
            }
            for c in consult_rows
        ],
        "appointments": [
            {
                "id": a[0], "doctor_id": a[1], "doctor_name": a[2],
                "doctor_specialty": a[3], "hospital_name": a[4],
                "appointment_date": a[5], "appointment_type": a[6],
                "reason": a[7], "status": a[8], "created_at": a[9],
            }
            for a in appt_rows
        ],
        "reminders": [
            {
                "id": rem[0], "title": rem[1], "category": rem[2],
                "due_at": rem[3], "recurrence": rem[4],
                "is_completed": bool(rem[5]), "notes": rem[6],
            }
            for rem in rem_rows
        ],
        "timeline": timeline[:20],
    }


@router.patch("/profile")
async def update_patient_profile(
    req: ProfileSettingsUpdate,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Update authenticated user's profile and linked patient health demographics."""
    ensure_runtime_schema()
    con = get_db_connection()
    uid = current_user["id"]
    patient_id = _resolve_or_create_patient_id(con, current_user)

    if req.name is not None:
        con.execute("UPDATE users SET full_name = ? WHERE id = ?", (req.name.strip(), uid))
        con.execute("UPDATE patients SET name = ? WHERE id = ?", (req.name.strip(), patient_id))
    if req.hospital is not None:
        con.execute("UPDATE users SET hospital_name = ? WHERE id = ?", (req.hospital.strip(), uid))
    if req.preferred_language is not None:
        lang = req.preferred_language if req.preferred_language in SUPPORTED_LANGUAGES else "en"
        con.execute("UPDATE users SET preferred_language = ? WHERE id = ?", (lang, uid))
    if req.age is not None:
        con.execute("UPDATE patients SET age = ? WHERE id = ?", (req.age, patient_id))
    if req.gender is not None:
        con.execute("UPDATE patients SET gender = ? WHERE id = ?", (req.gender.strip()[:30], patient_id))
    if req.phone is not None:
        con.execute("UPDATE patients SET contact = ? WHERE id = ?", (req.phone.strip()[:40], patient_id))
    if req.abha_id is not None and req.abha_id.strip():
        con.execute("UPDATE patients SET abha_id = ? WHERE id = ?", (encrypt_field(req.abha_id.strip()[:60]), patient_id))

    con.commit()
    return {"status": "updated", "patient_id": patient_id}


# ---------------------------------------------------------------------------
# 2. AI Skin & Rash Analyzer (Top Priority)
# ---------------------------------------------------------------------------
@router.post("/skin-assessments")
async def create_skin_assessment(
    body_area: str = Form("Unspecified skin area"),
    duration_text: str = Form(""),
    itching: bool = Form(False),
    pain: bool = Form(False),
    burning: bool = Form(False),
    swelling: bool = Form(False),
    spreading: bool = Form(False),
    fever: bool = Form(False),
    oozing_or_blisters: bool = Form(False),
    notes: str = Form(""),
    allergies_text: str = Form(""),
    medications_text: str = Form(""),
    breathing_difficulty: bool = Form(False),
    tongue_or_throat_swelling: bool = Form(False),
    rapid_worsening: bool = Form(False),
    severe_illness_or_dizziness: bool = Form(False),
    consent_external_vision: bool = Form(False),
    language: str = Form("en"),
    images: Optional[List[UploadFile]] = File(None),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Run immediate emergency triage, image quality check, and vision-capable skin assessment."""
    ensure_runtime_schema()
    con = get_db_connection()
    patient_id = _resolve_or_create_patient_id(con, current_user)
    consents = _get_user_consents(con, current_user["id"])

    # Honor explicit request consent or saved user consent preference
    effective_consent = bool(consent_external_vision or consents.get("external_vision", False))
    if consent_external_vision and not consents.get("external_vision"):
        con.execute(
            """
            INSERT INTO patient_consents (id, user_id, patient_id, consent_type, granted, updated_at)
            VALUES (?, ?, ?, 'external_vision', 1, ?)
            ON CONFLICT(user_id, consent_type) DO UPDATE SET granted = 1, updated_at = excluded.updated_at
            """,
            (f"con-{uuid.uuid4().hex[:8]}", current_user["id"], patient_id, _now_iso()),
        )
        con.commit()

    uploaded_payloads = []
    if images:
        for img in images[:4]:
            raw = await img.read()
            if raw:
                uploaded_payloads.append((img.filename or "skin_photo.jpg", raw, img.content_type or "image/jpeg"))

    try:
        result = await run_skin_rash_assessment(
            user_id=current_user["id"],
            patient_id=patient_id,
            image_files=uploaded_payloads,
            body_area=body_area,
            duration_text=duration_text,
            symptoms={
                "itching": itching,
                "pain": pain,
                "burning": burning,
                "swelling": swelling,
                "spreading": spreading,
                "fever": fever,
                "oozing_or_blisters": oozing_or_blisters,
                "severe_pain": pain and rapid_worsening,
                "notes": notes,
            },
            emergency_flags={
                "breathing_difficulty": breathing_difficulty,
                "tongue_or_throat_swelling": tongue_or_throat_swelling,
                "rapid_worsening": rapid_worsening,
                "severe_illness_or_dizziness": severe_illness_or_dizziness,
            },
            allergies_text=allergies_text,
            medications_text=medications_text,
            consent_external_vision=effective_consent,
            language=language if language in SUPPORTED_LANGUAGES else "en",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    log_audit_event(
        user_id=current_user["id"],
        user_name=_actor_name(current_user),
        user_role=current_user["role"],
        action="SKIN_ASSESSMENT",
        details=f"Skin check ({body_area}) -> status={result.get('status')} urgency={result.get('urgency_level')}",
        entity_type="skin_assessment",
        entity_id=result.get("id"),
        tenant_id=current_user.get("tenant_id") or "ten-community",
    )
    return result


@router.get("/skin-assessments")
async def list_skin_assessments(current_user: Dict[str, Any] = Depends(get_current_user)):
    """List the authenticated user's saved skin & rash assessments."""
    ensure_runtime_schema()
    con = get_db_connection()
    rows = con.execute(
        """
        SELECT id, body_area, duration_text, symptoms_json, allergies_text, medications_text,
               emergency_flagged, emergency_reasons_json, image_quality_json, vision_provider,
               vision_model, status, urgency_level, ai_summary_json, shared_with_doctor,
               doctor_reviewed, doctor_notes, created_at
        FROM skin_assessments WHERE user_id = ? ORDER BY created_at DESC LIMIT 30
        """,
        (current_user["id"],),
    ).fetchall()

    items = []
    for r in rows:
        imgs = json.loads(r[8] or "[]")
        for im in imgs:
            im["url"] = f"/api/v1/patient-portal/skin-assessments/{r[0]}/image/{im['id']}"
        items.append({
            "id": r[0],
            "body_area": r[1],
            "duration_text": r[2],
            "symptoms": json.loads(r[3] or "{}"),
            "allergies_text": r[4],
            "medications_text": r[5],
            "emergency_flagged": bool(r[6]),
            "emergency_reasons": json.loads(r[7] or "[]"),
            "images": imgs,
            "vision_provider": r[9],
            "vision_model": r[10],
            "status": r[11],
            "urgency_level": r[12],
            "summary": json.loads(r[13] or "{}"),
            "shared_with_doctor": bool(r[14]),
            "doctor_reviewed": bool(r[15]),
            "doctor_notes": r[16] or "",
            "created_at": r[17],
        })
    return {"assessments": items}


@router.get("/skin-assessments/{assessment_id}/image/{image_id}")
async def get_skin_assessment_image(
    assessment_id: str,
    image_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Serve private skin photograph strictly to owner, admin, or consented clinician."""
    ensure_runtime_schema()
    con = get_db_connection()
    row = con.execute(
        "SELECT user_id, image_paths_json, shared_with_doctor FROM skin_assessments WHERE id = ?",
        (assessment_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Skin assessment not found.")

    owner_id, paths_raw, shared_flag = row
    role = current_user.get("role")
    is_owner = owner_id == current_user["id"]
    is_consented_clinician = bool(shared_flag) and role in ("doctor", "ayush_practitioner", "terminology_expert")
    if not (is_owner or role == "admin" or is_consented_clinician):
        raise HTTPException(status_code=403, detail="Access denied. Skin photographs are strictly private.")

    safe_img_id = os.path.basename(image_id)
    if not safe_img_id.startswith("skin-"):
        raise HTTPException(status_code=400, detail="Invalid image identifier.")

    stored_paths = json.loads(paths_raw or "[]")
    target_filename = f"{safe_img_id}.jpg"
    if not any(os.path.basename(p) == target_filename for p in stored_paths):
        raise HTTPException(status_code=404, detail="Skin image not found in assessment.")

    abs_file = os.path.join(SKIN_UPLOAD_DIR, target_filename)
    if not os.path.isfile(abs_file):
        raise HTTPException(status_code=404, detail="Stored skin image file unavailable.")

    return FileResponse(abs_file, media_type="image/jpeg")


@router.post("/skin-assessments/{assessment_id}/share")
async def share_skin_assessment(
    assessment_id: str,
    shared: bool = Query(True),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Patient toggles sharing of their skin assessment with healthcare professionals."""
    ensure_runtime_schema()
    con = get_db_connection()
    row = con.execute("SELECT user_id FROM skin_assessments WHERE id = ?", (assessment_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Skin assessment not found.")
    if row[0] != current_user["id"] and current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Only the patient owner can change sharing consent.")

    con.execute(
        "UPDATE skin_assessments SET shared_with_doctor = ? WHERE id = ?",
        (1 if shared else 0, assessment_id),
    )
    con.commit()
    log_audit_event(
        user_id=current_user["id"],
        user_name=_actor_name(current_user),
        user_role=current_user["role"],
        action="SKIN_SHARE_TOGGLE",
        details=f"Patient set shared_with_doctor={shared} for {assessment_id}",
        entity_type="skin_assessment",
        entity_id=assessment_id,
        tenant_id=current_user.get("tenant_id") or "ten-community",
    )
    return {"id": assessment_id, "shared_with_doctor": bool(shared)}


# ---------------------------------------------------------------------------
# 3. Interactive Body Map & Smart Symptom Checker
# ---------------------------------------------------------------------------
@router.get("/body-map-catalog")
async def get_body_map_catalog(current_user: Dict[str, Any] = Depends(get_current_user)):
    """Return interactive front/back body regions and searchable symptom catalog."""
    return {
        "regions": BODY_MAP_REGIONS,
        "symptoms": COMMON_SYMPTOM_CATALOG,
        "languages": SUPPORTED_LANGUAGES,
    }


@router.post("/symptom-assessments")
async def create_symptom_assessment(
    req: SymptomAssessmentRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Evaluate selected symptoms + body regions into educational preliminary guidance."""
    ensure_runtime_schema()
    con = get_db_connection()
    patient_id = _resolve_or_create_patient_id(con, current_user)
    result = await assess_patient_symptoms(
        user_id=current_user["id"],
        patient_id=patient_id,
        body_regions=req.body_regions,
        symptoms=req.symptoms,
        duration_text=req.duration_text,
        severity=req.severity,
        frequency=req.frequency,
        associated_symptoms=req.associated_symptoms,
        history_text=req.history_text,
        medications_text=req.medications_text,
        allergies_text=req.allergies_text,
        free_text=req.free_text,
        language=req.language if req.language in SUPPORTED_LANGUAGES else "en",
    )
    log_audit_event(
        user_id=current_user["id"],
        user_name=_actor_name(current_user),
        user_role=current_user["role"],
        action="SYMPTOM_ASSESSMENT",
        details=f"Symptom check ({len(req.symptoms)} symptoms, urgency={result.get('urgency_level')})",
        entity_type="symptom_assessment",
        entity_id=result.get("id"),
        tenant_id=current_user.get("tenant_id") or "ten-community",
    )
    return result


@router.get("/symptom-assessments")
async def list_symptom_assessments(current_user: Dict[str, Any] = Depends(get_current_user)):
    """List saved symptom checks for the signed-in user."""
    ensure_runtime_schema()
    con = get_db_connection()
    rows = con.execute(
        """
        SELECT id, body_regions_json, symptoms_json, duration_text, severity, frequency,
               associated_symptoms_json, emergency_flagged, urgency_level, ai_assessment_json,
               shared_with_doctor, doctor_reviewed, doctor_notes, created_at
        FROM symptom_assessments WHERE user_id = ? ORDER BY created_at DESC LIMIT 30
        """,
        (current_user["id"],),
    ).fetchall()
    return {
        "assessments": [
            {
                "id": r[0],
                "body_regions": json.loads(r[1] or "[]"),
                "symptoms": json.loads(r[2] or "[]"),
                "duration_text": r[3],
                "severity": r[4],
                "frequency": r[5],
                "associated_symptoms": json.loads(r[6] or "[]"),
                "emergency_flagged": bool(r[7]),
                "urgency_level": r[8],
                "assessment": json.loads(r[9] or "{}"),
                "shared_with_doctor": bool(r[10]),
                "doctor_reviewed": bool(r[11]),
                "doctor_notes": r[12] or "",
                "created_at": r[13],
            }
            for r in rows
        ]
    }


@router.post("/symptom-assessments/{assessment_id}/share")
async def share_symptom_assessment(
    assessment_id: str,
    shared: bool = Query(True),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Patient toggles sharing of a symptom assessment with doctors."""
    ensure_runtime_schema()
    con = get_db_connection()
    row = con.execute("SELECT user_id FROM symptom_assessments WHERE id = ?", (assessment_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Symptom assessment not found.")
    if row[0] != current_user["id"] and current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Access denied.")
    con.execute("UPDATE symptom_assessments SET shared_with_doctor = ? WHERE id = ?", (1 if shared else 0, assessment_id))
    con.commit()
    return {"id": assessment_id, "shared_with_doctor": bool(shared)}


# ---------------------------------------------------------------------------
# 4. Personal AI Health Assistant (Multilingual + Grounded + Structured)
# ---------------------------------------------------------------------------
@router.post("/health-chat")
async def patient_health_chat(
    req: HealthChatRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Respond with a structured 6-part patient health answer in the requested language."""
    ensure_runtime_schema()
    con = get_db_connection()
    _resolve_or_create_patient_id(con, current_user)
    return await generate_structured_health_reply(
        user_id=current_user["id"],
        tenant_id=current_user.get("tenant_id") or "ten-community",
        role=current_user.get("role") or "patient",
        question=req.question,
        language=req.language if req.language in SUPPORTED_LANGUAGES else "en",
        document_ids=req.document_ids,
        body_regions=req.body_regions,
        include_web_info=req.include_web_info,
    )


# ---------------------------------------------------------------------------
# 5. AI Medical Report Analyzer
# ---------------------------------------------------------------------------
@router.post("/reports/analyze")
async def upload_and_analyze_medical_report(
    file: UploadFile = File(...),
    save_to_record: bool = Form(True),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Upload PDF/image medical report, extract biomarkers against printed ranges, explain safely."""
    ensure_runtime_schema()
    con = get_db_connection()
    patient_id = _resolve_or_create_patient_id(con, current_user)
    consents = _get_user_consents(con, current_user["id"])

    if save_to_record and not consents.get("ai_assessment", True):
        raise HTTPException(status_code=403, detail="Consent for AI document analysis is disabled in Settings.")

    raw = await file.read()
    try:
        doc = save_and_process_document(
            raw_bytes=raw,
            filename=file.filename or "medical_report.pdf",
            content_type=file.content_type or "",
            tenant_id=current_user.get("tenant_id") or "ten-community",
            user_id=current_user["id"],
            patient_id=patient_id if save_to_record else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    analysis = analyze_uploaded_medical_report(doc)
    log_audit_event(
        user_id=current_user["id"],
        user_name=_actor_name(current_user),
        user_role=current_user["role"],
        action="REPORT_ANALYZE",
        details=f"Analyzed medical report '{doc['filename']}' ({analysis['report_category']})",
        entity_type="patient_document",
        entity_id=doc["id"],
        tenant_id=current_user.get("tenant_id") or "ten-community",
    )
    return {
        "document": {
            "id": doc["id"],
            "filename": doc["filename"],
            "extraction_method": doc["extraction_method"],
            "page_count": doc["page_count"],
            "extracted_preview": doc["extracted_preview"],
            "detected_codes": doc["detected_codes"],
            "created_at": doc["created_at"],
        },
        "analysis": analysis,
    }


@router.get("/reports")
async def list_patient_reports(current_user: Dict[str, Any] = Depends(get_current_user)):
    """List uploaded medical reports belonging strictly to the signed-in patient."""
    ensure_runtime_schema()
    con = get_db_connection()
    patient_id = _resolve_or_create_patient_id(con, current_user)
    docs = list_documents(
        tenant_id=current_user.get("tenant_id") or "ten-community",
        role=current_user.get("role") or "patient",
        patient_id=patient_id,
        user_id=current_user["id"],
        limit=30,
    )
    return {"reports": docs}


@router.get("/reports/{doc_id}")
async def get_patient_report_analysis(
    doc_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Fetch full structured analysis for an existing uploaded patient document."""
    try:
        doc = get_document_by_id(
            doc_id,
            tenant_id=current_user.get("tenant_id") or "ten-community",
            role=current_user.get("role") or "patient",
            user_id=current_user["id"],
            include_text=True,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))

    if not doc:
        raise HTTPException(status_code=404, detail="Medical report not found.")

    if current_user.get("role") == "patient" and doc.get("uploaded_by") != current_user["id"]:
        raise HTTPException(status_code=403, detail="Patients can only view their own uploaded reports.")

    analysis = analyze_uploaded_medical_report(doc)
    return {
        "document": {
            "id": doc["id"],
            "filename": doc["filename"],
            "extraction_method": doc["extraction_method"],
            "page_count": doc["page_count"],
            "extracted_preview": doc["extracted_preview"],
            "detected_codes": doc["detected_codes"],
            "created_at": doc["created_at"],
        },
        "analysis": analysis,
    }


# ---------------------------------------------------------------------------
# 6. Health Measurements, Allergies, Medications & Medication Education
# ---------------------------------------------------------------------------
@router.get("/measurements")
async def list_measurements(
    metric_type: Optional[str] = Query(None),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    ensure_runtime_schema()
    con = get_db_connection()
    if metric_type:
        rows = con.execute(
            "SELECT id, metric_type, value_numeric, value_secondary, value_text, unit, source_type, notes, recorded_at FROM health_measurements WHERE user_id = ? AND metric_type = ? ORDER BY recorded_at DESC LIMIT 60",
            (current_user["id"], metric_type),
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT id, metric_type, value_numeric, value_secondary, value_text, unit, source_type, notes, recorded_at FROM health_measurements WHERE user_id = ? ORDER BY recorded_at DESC LIMIT 60",
            (current_user["id"],),
        ).fetchall()
    return {
        "measurements": [
            {
                "id": r[0], "metric_type": r[1], "value_numeric": r[2],
                "value_secondary": r[3], "value_text": r[4], "unit": r[5],
                "source_type": r[6], "notes": r[7], "recorded_at": r[8],
            }
            for r in rows
        ]
    }


@router.post("/measurements", status_code=status.HTTP_201_CREATED)
async def create_measurement(
    req: MeasurementCreateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    ensure_runtime_schema()
    con = get_db_connection()
    patient_id = _resolve_or_create_patient_id(con, current_user)
    mid = f"meas-{uuid.uuid4().hex[:8]}"
    now = _now_iso()
    rec_at = req.recorded_at or now
    con.execute(
        """
        INSERT INTO health_measurements (
            id, user_id, patient_id, metric_type, value_numeric, value_secondary,
            value_text, unit, source_type, notes, recorded_at, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'patient_entered', ?, ?, ?)
        """,
        (
            mid, current_user["id"], patient_id, req.metric_type.strip().lower(),
            req.value_numeric, req.value_secondary, sanitize_ai_text(req.value_text),
            req.unit.strip(), sanitize_ai_text(req.notes), rec_at, now,
        ),
    )
    con.commit()
    return {"id": mid, "source_type": "patient_entered", "recorded_at": rec_at}


@router.delete("/measurements/{meas_id}")
async def delete_measurement(meas_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    con = get_db_connection()
    row = con.execute("SELECT user_id FROM health_measurements WHERE id = ?", (meas_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Measurement not found.")
    if row[0] != current_user["id"]:
        raise HTTPException(status_code=403, detail="Access denied.")
    con.execute("DELETE FROM health_measurements WHERE id = ?", (meas_id,))
    con.commit()
    return {"deleted": meas_id}


@router.get("/allergies")
async def list_allergies(current_user: Dict[str, Any] = Depends(get_current_user)):
    ensure_runtime_schema()
    con = get_db_connection()
    rows = con.execute(
        "SELECT id, allergen, reaction, severity, source_type, created_at FROM patient_allergies WHERE user_id = ? ORDER BY created_at DESC",
        (current_user["id"],),
    ).fetchall()
    return {"allergies": [{"id": r[0], "allergen": r[1], "reaction": r[2], "severity": r[3], "source_type": r[4], "created_at": r[5]} for r in rows]}


@router.post("/allergies", status_code=status.HTTP_201_CREATED)
async def create_allergy(req: AllergyCreateRequest, current_user: Dict[str, Any] = Depends(get_current_user)):
    ensure_runtime_schema()
    con = get_db_connection()
    patient_id = _resolve_or_create_patient_id(con, current_user)
    aid = f"alg-{uuid.uuid4().hex[:8]}"
    now = _now_iso()
    con.execute(
        "INSERT INTO patient_allergies (id, user_id, patient_id, allergen, reaction, severity, source_type, created_at) VALUES (?, ?, ?, ?, ?, ?, 'patient_entered', ?)",
        (aid, current_user["id"], patient_id, sanitize_ai_text(req.allergen), sanitize_ai_text(req.reaction), req.severity, now),
    )
    con.commit()
    return {"id": aid, "allergen": req.allergen, "source_type": "patient_entered", "created_at": now}


@router.delete("/allergies/{allergy_id}")
async def delete_allergy(allergy_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    con = get_db_connection()
    row = con.execute("SELECT user_id FROM patient_allergies WHERE id = ?", (allergy_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Allergy record not found.")
    if row[0] != current_user["id"]:
        raise HTTPException(status_code=403, detail="Access denied.")
    con.execute("DELETE FROM patient_allergies WHERE id = ?", (allergy_id,))
    con.commit()
    return {"deleted": allergy_id}


@router.get("/medications")
async def list_medications(current_user: Dict[str, Any] = Depends(get_current_user)):
    ensure_runtime_schema()
    con = get_db_connection()
    rows = con.execute(
        "SELECT id, medication_name, dosage, frequency, purpose, is_active, source_type, created_at FROM patient_medications WHERE user_id = ? ORDER BY created_at DESC",
        (current_user["id"],),
    ).fetchall()
    return {
        "medications": [
            {
                "id": r[0], "medication_name": r[1], "dosage": r[2], "frequency": r[3],
                "purpose": r[4], "is_active": bool(r[5]), "source_type": r[6], "created_at": r[7],
            }
            for r in rows
        ]
    }


@router.post("/medications", status_code=status.HTTP_201_CREATED)
async def create_medication(req: MedicationCreateRequest, current_user: Dict[str, Any] = Depends(get_current_user)):
    ensure_runtime_schema()
    con = get_db_connection()
    patient_id = _resolve_or_create_patient_id(con, current_user)
    mid = f"med-{uuid.uuid4().hex[:8]}"
    now = _now_iso()
    con.execute(
        "INSERT INTO patient_medications (id, user_id, patient_id, medication_name, dosage, frequency, purpose, is_active, source_type, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'patient_entered', ?)",
        (mid, current_user["id"], patient_id, sanitize_ai_text(req.medication_name), sanitize_ai_text(req.dosage), sanitize_ai_text(req.frequency), sanitize_ai_text(req.purpose), now),
    )
    con.commit()
    return {"id": mid, "medication_name": req.medication_name, "source_type": "patient_entered", "created_at": now}


@router.delete("/medications/{med_id}")
async def delete_medication(med_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    con = get_db_connection()
    row = con.execute("SELECT user_id FROM patient_medications WHERE id = ?", (med_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Medication record not found.")
    if row[0] != current_user["id"]:
        raise HTTPException(status_code=403, detail="Access denied.")
    con.execute("DELETE FROM patient_medications WHERE id = ?", (med_id,))
    con.commit()
    return {"deleted": med_id}


@router.get("/medications/education")
async def get_medication_education(name: str = Query(..., min_length=2), current_user: Dict[str, Any] = Depends(get_current_user)):
    """Look up non-prescriptive educational information for a medication."""
    return await lookup_medication_education(name)


# ---------------------------------------------------------------------------
# 7. Consent Management, Patient Data Export & Account Deletion (DPDP-Aligned)
# ---------------------------------------------------------------------------
@router.get("/consents")
async def get_consents(current_user: Dict[str, Any] = Depends(get_current_user)):
    ensure_runtime_schema()
    con = get_db_connection()
    _resolve_or_create_patient_id(con, current_user)
    return {"consents": _get_user_consents(con, current_user["id"])}


@router.put("/consents")
async def update_consents(
    req: ConsentUpdateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    ensure_runtime_schema()
    con = get_db_connection()
    uid = current_user["id"]
    patient_id = _resolve_or_create_patient_id(con, current_user)
    now = _now_iso()

    for key in ("ai_assessment", "external_vision", "doctor_sharing"):
        val = getattr(req, key)
        if val is not None:
            con.execute(
                """
                INSERT INTO patient_consents (id, user_id, patient_id, consent_type, granted, granted_to_doctor_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, consent_type) DO UPDATE SET
                    granted = excluded.granted,
                    granted_to_doctor_id = COALESCE(excluded.granted_to_doctor_id, patient_consents.granted_to_doctor_id),
                    updated_at = excluded.updated_at
                """,
                (f"con-{uuid.uuid4().hex[:8]}", uid, patient_id, key, 1 if val else 0, req.granted_to_doctor_id, now),
            )
    con.commit()
    log_audit_event(
        user_id=uid,
        user_name=_actor_name(current_user),
        user_role=current_user["role"],
        action="CONSENT_UPDATE",
        details="Patient updated privacy consent preferences",
        entity_type="patient_consents",
        entity_id=uid,
        tenant_id=current_user.get("tenant_id") or "ten-community",
    )
    return {"consents": _get_user_consents(con, uid)}


@router.get("/export-my-data")
async def export_my_health_data(current_user: Dict[str, Any] = Depends(get_current_user)):
    """Export the authenticated user's personal health records cleanly as JSON."""
    dash = await get_patient_dashboard(current_user)
    log_audit_event(
        user_id=current_user["id"],
        user_name=_actor_name(current_user),
        user_role=current_user["role"],
        action="PATIENT_DATA_EXPORT",
        details="Patient downloaded personal health record archive",
        entity_type="patient_export",
        entity_id=current_user["id"],
        tenant_id=current_user.get("tenant_id") or "ten-community",
    )
    return JSONResponse(
        content={"exported_at": _now_iso(), "ayushbridge_export": dash},
        headers={"Content-Disposition": 'attachment; filename="ayushbridge-health-export.json"'},
    )


@router.delete("/delete-my-account")
async def delete_my_patient_account(
    confirm: bool = Query(False),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Anonymize/purge self-registered patient records upon explicit confirmation."""
    if not confirm:
        raise HTTPException(status_code=400, detail="Pass confirm=true to delete your personal health account.")
    if current_user.get("role") == "admin":
        raise HTTPException(status_code=403, detail="Administrator accounts cannot self-delete via patient portal.")

    ensure_runtime_schema()
    con = get_db_connection()
    uid = current_user["id"]

    # Clean uploaded skin files belonging to this user
    skin_rows = con.execute("SELECT image_paths_json FROM skin_assessments WHERE user_id = ?", (uid,)).fetchall()
    for r in skin_rows:
        for rel in json.loads(r[0] or "[]"):
            abs_p = os.path.join(SKIN_UPLOAD_DIR, os.path.basename(rel))
            if os.path.isfile(abs_p):
                try:
                    os.remove(abs_p)
                except OSError:
                    pass

    for tbl in (
        "skin_assessments", "symptom_assessments", "health_measurements",
        "patient_allergies", "patient_medications", "patient_consents",
        "appointments", "health_reminders", "doctor_summaries",
    ):
        con.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (uid,))
    con.execute("UPDATE patients SET is_archived = 1, abha_id = ?, contact = NULL WHERE owner_user_id = ?", (f"DELETED-{uid}", uid))
    con.execute("UPDATE users SET is_active = 0, token_version = COALESCE(token_version, 1) + 1 WHERE id = ?", (uid,))
    con.execute("DELETE FROM user_sessions WHERE user_id = ?", (uid,))
    con.commit()

    log_audit_event(
        user_id=uid,
        user_name=_actor_name(current_user),
        user_role=current_user["role"],
        action="ACCOUNT_DELETION",
        details="Patient requested self-service account & health record deletion",
        entity_type="user",
        entity_id=uid,
        tenant_id=current_user.get("tenant_id") or "ten-community",
    )
    return {"status": "deleted", "message": "Your personal health data has been deleted and your session revoked."}


# ---------------------------------------------------------------------------
# 8. Find a Doctor, Appointments, Reminders & Doctor-Ready Summary
# ---------------------------------------------------------------------------
@router.get("/doctors")
async def list_available_doctors(
    q: Optional[str] = Query(None),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """List verified healthcare professionals registered on AYUSHBridge."""
    ensure_runtime_schema()
    con = get_db_connection()
    rows = con.execute(
        """
        SELECT id, full_name, role, hospital_name, specialty
        FROM users
        WHERE is_active = 1 AND role IN ('doctor', 'ayush_practitioner', 'terminology_expert')
        ORDER BY full_name ASC
        """
    ).fetchall()

    results = []
    q_low = (q or "").strip().lower()
    for r in rows:
        specialty = r[4] or (
            "Ayurveda / Siddha / Unani" if r[2] == "ayush_practitioner"
            else "Modern Medicine (MBBS/MD)" if r[2] == "doctor"
            else "Clinical Terminology Specialist"
        )
        item = {
            "id": r[0],
            "name": r[1],
            "role": r[2],
            "specialty": specialty,
            "hospital": r[3] or "AYUSHBridge Network Clinic",
        }
        if not q_low or q_low in f"{item['name']} {item['specialty']} {item['hospital']}".lower():
            results.append(item)
    return {"doctors": results}


@router.get("/appointments")
async def list_appointments(current_user: Dict[str, Any] = Depends(get_current_user)):
    ensure_runtime_schema()
    con = get_db_connection()
    uid = current_user["id"]
    role = current_user.get("role")
    if role in ("doctor", "ayush_practitioner", "admin"):
        rows = con.execute(
            "SELECT id, user_id, doctor_id, doctor_name, doctor_specialty, hospital_name, appointment_date, appointment_type, reason, status, shared_summary_id, created_at FROM appointments WHERE doctor_id = ? OR user_id = ? ORDER BY appointment_date ASC",
            (uid, uid),
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT id, user_id, doctor_id, doctor_name, doctor_specialty, hospital_name, appointment_date, appointment_type, reason, status, shared_summary_id, created_at FROM appointments WHERE user_id = ? ORDER BY appointment_date ASC",
            (uid,),
        ).fetchall()
    return {
        "appointments": [
            {
                "id": r[0], "user_id": r[1], "doctor_id": r[2], "doctor_name": r[3],
                "doctor_specialty": r[4], "hospital_name": r[5], "appointment_date": r[6],
                "appointment_type": r[7], "reason": r[8], "status": r[9],
                "shared_summary_id": r[10], "created_at": r[11],
            }
            for r in rows
        ]
    }


@router.post("/appointments", status_code=status.HTTP_201_CREATED)
async def create_appointment(
    req: AppointmentCreateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    ensure_runtime_schema()
    con = get_db_connection()
    patient_id = _resolve_or_create_patient_id(con, current_user)
    doc_row = con.execute(
        "SELECT id, full_name, role, hospital_name, specialty FROM users WHERE id = ? AND is_active = 1",
        (req.doctor_id,),
    ).fetchone()
    if not doc_row:
        raise HTTPException(status_code=404, detail="Selected healthcare professional not found.")

    aid = f"apt-{uuid.uuid4().hex[:8]}"
    now = _now_iso()
    spec = doc_row[4] or ("AYUSH Practitioner" if doc_row[2] == "ayush_practitioner" else "Physician")
    con.execute(
        """
        INSERT INTO appointments (
            id, user_id, patient_id, doctor_id, doctor_name, doctor_specialty,
            hospital_name, appointment_date, appointment_type, reason, status,
            shared_summary_id, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', ?, ?)
        """,
        (
            aid, current_user["id"], patient_id, doc_row[0], doc_row[1], spec,
            doc_row[3] or "AYUSHBridge Network Clinic", req.appointment_date.strip(),
            req.appointment_type.strip(), sanitize_ai_text(req.reason), req.shared_summary_id, now,
        ),
    )
    con.commit()
    return {"id": aid, "doctor_name": doc_row[1], "status": "scheduled", "appointment_date": req.appointment_date}


@router.patch("/appointments/{apt_id}")
async def update_appointment_status(
    apt_id: str,
    req: AppointmentStatusPatch,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    con = get_db_connection()
    row = con.execute("SELECT user_id, doctor_id FROM appointments WHERE id = ?", (apt_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Appointment not found.")
    if current_user["id"] not in (row[0], row[1]) and current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Access denied.")
    con.execute("UPDATE appointments SET status = ? WHERE id = ?", (req.status, apt_id))
    con.commit()
    return {"id": apt_id, "status": req.status}


@router.get("/reminders")
async def list_reminders(current_user: Dict[str, Any] = Depends(get_current_user)):
    ensure_runtime_schema()
    con = get_db_connection()
    rows = con.execute(
        "SELECT id, title, category, due_at, recurrence, is_completed, notes, created_at FROM health_reminders WHERE user_id = ? ORDER BY is_completed ASC, due_at ASC",
        (current_user["id"],),
    ).fetchall()
    return {
        "reminders": [
            {
                "id": r[0], "title": r[1], "category": r[2], "due_at": r[3],
                "recurrence": r[4], "is_completed": bool(r[5]), "notes": r[6], "created_at": r[7],
            }
            for r in rows
        ]
    }


@router.post("/reminders", status_code=status.HTTP_201_CREATED)
async def create_reminder(req: ReminderCreateRequest, current_user: Dict[str, Any] = Depends(get_current_user)):
    ensure_runtime_schema()
    con = get_db_connection()
    rid = f"rem-{uuid.uuid4().hex[:8]}"
    now = _now_iso()
    con.execute(
        "INSERT INTO health_reminders (id, user_id, title, category, due_at, recurrence, is_completed, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)",
        (rid, current_user["id"], sanitize_ai_text(req.title), req.category.strip(), req.due_at.strip(), req.recurrence.strip(), sanitize_ai_text(req.notes), now),
    )
    con.commit()
    return {"id": rid, "title": req.title, "due_at": req.due_at, "is_completed": False}


@router.patch("/reminders/{rem_id}/toggle")
async def toggle_reminder(rem_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    con = get_db_connection()
    row = con.execute("SELECT user_id, is_completed FROM health_reminders WHERE id = ?", (rem_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Reminder not found.")
    if row[0] != current_user["id"]:
        raise HTTPException(status_code=403, detail="Access denied.")
    new_val = 0 if row[1] else 1
    con.execute("UPDATE health_reminders SET is_completed = ? WHERE id = ?", (new_val, rem_id))
    con.commit()
    return {"id": rem_id, "is_completed": bool(new_val)}


@router.delete("/reminders/{rem_id}")
async def delete_reminder(rem_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    con = get_db_connection()
    row = con.execute("SELECT user_id FROM health_reminders WHERE id = ?", (rem_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Reminder not found.")
    if row[0] != current_user["id"]:
        raise HTTPException(status_code=403, detail="Access denied.")
    con.execute("DELETE FROM health_reminders WHERE id = ?", (rem_id,))
    con.commit()
    return {"deleted": rem_id}


@router.post("/doctor-summaries")
async def generate_doctor_summary(
    req: DoctorSummaryRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Compile doctor-ready consultation summary requiring patient approval before sharing."""
    ensure_runtime_schema()
    con = get_db_connection()
    patient_id = _resolve_or_create_patient_id(con, current_user)
    summary = compile_doctor_ready_summary(
        user_id=current_user["id"],
        patient_id=patient_id,
        doctor_id=req.doctor_id,
        approve_for_sharing=req.approve_for_sharing,
    )
    if req.approve_for_sharing:
        log_audit_event(
            user_id=current_user["id"],
            user_name=_actor_name(current_user),
            user_role=current_user["role"],
            action="DOCTOR_SUMMARY_SHARE",
            details=f"Patient approved & shared consultation summary {summary['id']}",
            entity_type="doctor_summary",
            entity_id=summary["id"],
            tenant_id=current_user.get("tenant_id") or "ten-community",
        )
    return summary


@router.get("/doctor-summaries")
async def list_doctor_summaries(current_user: Dict[str, Any] = Depends(get_current_user)):
    ensure_runtime_schema()
    con = get_db_connection()
    rows = con.execute(
        "SELECT id, title, summary_json, patient_approved, shared_at, created_at FROM doctor_summaries WHERE user_id = ? ORDER BY created_at DESC LIMIT 15",
        (current_user["id"],),
    ).fetchall()
    return {
        "summaries": [
            {
                "id": r[0], "title": r[1], "summary": json.loads(r[2] or "{}"),
                "patient_approved": bool(r[3]), "shared_at": r[4], "created_at": r[5],
            }
            for r in rows
        ]
    }


# ---------------------------------------------------------------------------
# 9. Clinician Shared-Records Portal (Strict Consent & Verification Boundary)
# ---------------------------------------------------------------------------
@router.get("/doctor/shared-records")
async def get_clinician_shared_records(
    current_user: Dict[str, Any] = Depends(
        require_roles(["doctor", "ayush_practitioner", "terminology_expert", "admin"])
    ),
):
    """Return ONLY patient-approved / shared assessments & summaries to authorized clinicians."""
    ensure_runtime_schema()
    con = get_db_connection()

    skin_rows = con.execute(
        """
        SELECT s.id, u.full_name, s.body_area, s.duration_text, s.urgency_level, s.status,
               s.ai_summary_json, s.image_quality_json, s.doctor_reviewed, s.doctor_notes, s.created_at
        FROM skin_assessments s
        JOIN users u ON u.id = s.user_id
        WHERE s.shared_with_doctor = 1
        ORDER BY s.created_at DESC LIMIT 30
        """
    ).fetchall()

    sym_rows = con.execute(
        """
        SELECT sa.id, u.full_name, sa.body_regions_json, sa.symptoms_json, sa.duration_text,
               sa.severity, sa.urgency_level, sa.ai_assessment_json, sa.doctor_reviewed, sa.doctor_notes, sa.created_at
        FROM symptom_assessments sa
        JOIN users u ON u.id = sa.user_id
        WHERE sa.shared_with_doctor = 1
        ORDER BY sa.created_at DESC LIMIT 30
        """
    ).fetchall()

    sum_rows = con.execute(
        """
        SELECT ds.id, u.full_name, ds.title, ds.summary_json, ds.shared_at, ds.created_at
        FROM doctor_summaries ds
        JOIN users u ON u.id = ds.user_id
        WHERE ds.patient_approved = 1
        ORDER BY ds.created_at DESC LIMIT 30
        """
    ).fetchall()

    skin_items = []
    for r in skin_rows:
        imgs = json.loads(r[7] or "[]")
        for im in imgs:
            im["url"] = f"/api/v1/patient-portal/skin-assessments/{r[0]}/image/{im['id']}"
        skin_items.append({
            "id": r[0], "patient_name": r[1], "body_area": r[2], "duration_text": r[3],
            "urgency_level": r[4], "status": r[5],
            "ai_summary": json.loads(r[6] or "{}"),
            "images": imgs, "doctor_reviewed": bool(r[8]),
            "doctor_notes": r[9] or "", "created_at": r[10],
            "data_origin": "patient_shared_ai_preliminary",
        })

    return {
        "shared_skin_assessments": skin_items,
        "shared_symptom_assessments": [
            {
                "id": r[0], "patient_name": r[1],
                "body_regions": json.loads(r[2] or "[]"),
                "symptoms": json.loads(r[3] or "[]"),
                "duration_text": r[4], "severity": r[5], "urgency_level": r[6],
                "ai_assessment": json.loads(r[7] or "{}"),
                "doctor_reviewed": bool(r[8]), "doctor_notes": r[9] or "",
                "created_at": r[10], "data_origin": "patient_shared_ai_preliminary",
            }
            for r in sym_rows
        ],
        "shared_summaries": [
            {
                "id": r[0], "patient_name": r[1], "title": r[2],
                "summary": json.loads(r[3] or "{}"), "shared_at": r[4], "created_at": r[5],
                "data_origin": "patient_approved_summary",
            }
            for r in sum_rows
        ],
    }


@router.post("/doctor/skin-assessments/{assessment_id}/review")
async def clinician_review_skin_assessment(
    assessment_id: str,
    req: ClinicianReviewRequest,
    current_user: Dict[str, Any] = Depends(
        require_roles(["doctor", "ayush_practitioner", "terminology_expert", "admin"])
    ),
):
    """Authorized clinician reviews shared skin assessment; does NOT auto-confirm FHIR diagnosis."""
    ensure_runtime_schema()
    con = get_db_connection()
    row = con.execute(
        "SELECT user_id, shared_with_doctor FROM skin_assessments WHERE id = ?",
        (assessment_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Skin assessment not found.")
    if not row[1] and current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Patient has not consented to share this skin assessment.")

    formatted_note = f"[{_actor_name(current_user)} ({current_user['role']}) @ {_now_iso()[:10]}]: {sanitize_ai_text(req.notes)}"
    if req.verified_diagnosis_note:
        formatted_note += f" | Clinician impression: {sanitize_ai_text(req.verified_diagnosis_note)}"

    con.execute(
        "UPDATE skin_assessments SET doctor_reviewed = 1, doctor_notes = ? WHERE id = ?",
        (formatted_note, assessment_id),
    )
    con.commit()
    log_audit_event(
        user_id=current_user["id"],
        user_name=_actor_name(current_user),
        user_role=current_user["role"],
        action="CLINICIAN_SKIN_REVIEW",
        details=f"Clinician reviewed shared skin assessment {assessment_id}",
        entity_type="skin_assessment",
        entity_id=assessment_id,
        tenant_id=current_user.get("tenant_id") or "ten-community",
    )
    return {"id": assessment_id, "doctor_reviewed": True, "doctor_notes": formatted_note}


@router.post("/doctor/symptom-assessments/{assessment_id}/review")
async def clinician_review_symptom_assessment(
    assessment_id: str,
    req: ClinicianReviewRequest,
    current_user: Dict[str, Any] = Depends(
        require_roles(["doctor", "ayush_practitioner", "terminology_expert", "admin"])
    ),
):
    """Authorized clinician adds verification review notes to a shared symptom check."""
    ensure_runtime_schema()
    con = get_db_connection()
    row = con.execute(
        "SELECT user_id, shared_with_doctor FROM symptom_assessments WHERE id = ?",
        (assessment_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Symptom assessment not found.")
    if not row[1] and current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Patient has not consented to share this assessment.")

    formatted_note = f"[{_actor_name(current_user)} ({current_user['role']}) @ {_now_iso()[:10]}]: {sanitize_ai_text(req.notes)}"
    con.execute(
        "UPDATE symptom_assessments SET doctor_reviewed = 1, doctor_notes = ? WHERE id = ?",
        (formatted_note, assessment_id),
    )
    con.commit()
    return {"id": assessment_id, "doctor_reviewed": True, "doctor_notes": formatted_note}
