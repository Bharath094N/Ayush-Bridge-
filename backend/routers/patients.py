import os
import uuid
import random
from datetime import datetime, timezone
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, HTTPException, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from backend.config import settings
from backend.data.healthcare_db import get_db_connection
from backend.models.terminology import DualCodeRequest
from backend.services.crypto_vault import encrypt_field, decrypt_field
from backend.services.document_reader import (
    delete_document_by_id,
    get_document_by_id,
    list_documents,
    save_and_process_document,
)
from backend.services.dual_coding_service import dual_coding_service
from backend.services.security import get_current_user, get_optional_current_user, log_user_activity, log_audit_event

router = APIRouter(
    prefix="/patients",
    tags=["Patient Records & Clinical Consultations"],
    dependencies=[Depends(get_current_user)],
)


class PatientRecord(BaseModel):
    id: str
    abha_id: str
    name: str
    age: int
    gender: str
    blood_group: Optional[str] = None
    contact: Optional[str] = None
    address: Optional[str] = None
    created_at: str


class CreatePatientRequest(BaseModel):
    name: str
    age: int
    gender: str
    abha_id: Optional[str] = None
    blood_group: Optional[str] = None
    contact: Optional[str] = None
    address: Optional[str] = None


class UpdatePatientRequest(BaseModel):
    name: Optional[str] = None
    age: Optional[int] = None
    gender: Optional[str] = None
    blood_group: Optional[str] = None
    contact: Optional[str] = None
    address: Optional[str] = None


class ConsultationRecord(BaseModel):
    id: str
    patient_id: str
    practitioner_id: str
    practitioner_name: str
    encounter_id: str
    visit_date: str
    diagnosis_text: str
    namaste_code: str
    namaste_display: str
    icd11_tm2_code: str
    icd11_tm2_display: str
    icd11_bio_code: Optional[str] = None
    icd11_bio_display: Optional[str] = None
    fhir_condition_id: str
    clinical_status: str
    verification_status: str
    notes: Optional[str] = None


class NewConsultationRequest(BaseModel):
    term: str
    practitioner_id: str = "usr-001"
    practitioner_name: str = "Dr. Amit Sharma"
    clinical_status: str = "active"
    verification_status: str = "confirmed"
    include_biomedical: bool = True
    notes: Optional[str] = None


class UpdateConsultationRequest(BaseModel):
    clinical_status: Optional[str] = None
    verification_status: Optional[str] = None
    notes: Optional[str] = None


class PatientDetailResponse(BaseModel):
    patient: PatientRecord
    consultations: List[ConsultationRecord]


@router.get("", response_model=List[PatientRecord], summary="List Authorized Tenant Patients")
async def list_patients(
    q: Optional[str] = Query(None, description="Optional search by name, ABHA ID, or patient ID"),
    include_archived: bool = Query(False, description="Include archived patient records"),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    from backend.data.healthcare_db import ensure_runtime_schema
    ensure_runtime_schema()
    con = get_db_connection()
    cur = con.cursor()
    show_archived = include_archived if isinstance(include_archived, bool) else False
    archive_clause = "" if show_archived else "COALESCE(is_archived, 0) = 0"

    if isinstance(current_user, dict) and current_user.get("role") != "admin":
        tenant_id = current_user.get("tenant_id") or "ten-community"
        where_parts = ["tenant_id = ?"]
        if archive_clause:
            where_parts.append(archive_clause)
        rows = cur.execute(
            f"SELECT id, abha_id, name, age, gender, blood_group, contact, address, created_at FROM patients WHERE {' AND '.join(where_parts)} ORDER BY created_at DESC",
            (tenant_id,),
        ).fetchall()
    else:
        where_sql = f"WHERE {archive_clause}" if archive_clause else ""
        rows = cur.execute(
            f"SELECT id, abha_id, name, age, gender, blood_group, contact, address, created_at FROM patients {where_sql} ORDER BY created_at DESC"
        ).fetchall()

    search_q = q.strip().lower() if isinstance(q, str) and q.strip() else ""
    records: List[PatientRecord] = []
    for r in rows:
        rec = PatientRecord(
            id=r[0],
            abha_id=decrypt_field(r[1]),
            name=r[2],
            age=r[3],
            gender=r[4],
            blood_group=r[5],
            contact=decrypt_field(r[6]) if r[6] else None,
            address=decrypt_field(r[7]) if r[7] else None,
            created_at=r[8],
        )
        if search_q:
            hay = f"{rec.id} {rec.name} {rec.abha_id}".lower()
            if search_q not in hay:
                continue
        records.append(rec)
    return records


@router.post("", response_model=PatientRecord, summary="Add New Patient")
async def create_patient(
    req: CreatePatientRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
):
    user_id = current_user["id"] if isinstance(current_user, dict) else "anonymous"
    tenant_id = current_user.get("tenant_id", "ten-community") if isinstance(current_user, dict) else "ten-community"
    patient_id = f"pt-{uuid.uuid4().hex[:6]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    abha_id = req.abha_id.strip() if req.abha_id and req.abha_id.strip() else f"91-{random.randint(1000, 9999)}-{random.randint(1000, 9999)}-{random.randint(1000, 9999)}"
    enc_abha = encrypt_field(abha_id)
    enc_contact = encrypt_field(req.contact.strip()) if req.contact else None
    enc_address = encrypt_field(req.address.strip()) if req.address else None

    con = get_db_connection()
    con.execute("""
        INSERT INTO patients (id, tenant_id, abha_id, name, age, gender, blood_group, contact, address, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        patient_id, tenant_id, enc_abha, req.name.strip(), req.age, req.gender.capitalize(),
        req.blood_group, enc_contact, enc_address, now_iso
    ))
    con.commit()

    log_user_activity(user_id, "patient_created", f"Registered new patient {req.name} ({patient_id})")

    return PatientRecord(
        id=patient_id,
        abha_id=abha_id,
        name=req.name.strip(),
        age=req.age,
        gender=req.gender.capitalize(),
        blood_group=req.blood_group,
        contact=req.contact,
        address=req.address,
        created_at=now_iso
    )


@router.put("/{patient_id}", response_model=PatientRecord, summary="Edit Patient Details")
async def update_patient(
    patient_id: str,
    req: UpdatePatientRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
):
    user_id = current_user["id"] if isinstance(current_user, dict) else "anonymous"
    con = get_db_connection()

    row = con.execute("SELECT id, tenant_id, abha_id FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Patient '{patient_id}' not found.")
    if isinstance(current_user, dict) and current_user.get("role") != "admin":
        if row[1] and row[1] != (current_user.get("tenant_id") or "ten-community"):
            raise HTTPException(status_code=403, detail="Access denied. Patient belongs to another clinical tenant.")

    updates = []
    params = []
    # Transparently encrypt legacy plaintext ABHA ID on write
    if row[2] and not str(row[2]).startswith(("enc:v2:", "enc:v1:")):
        updates.append("abha_id = ?")
        params.append(encrypt_field(str(row[2])))
    if req.name is not None and req.name.strip():
        updates.append("name = ?")
        params.append(req.name.strip())
    if req.age is not None:
        updates.append("age = ?")
        params.append(req.age)
    if req.gender is not None and req.gender.strip():
        updates.append("gender = ?")
        params.append(req.gender.capitalize())
    if req.blood_group is not None:
        updates.append("blood_group = ?")
        params.append(req.blood_group.strip())
    if req.contact is not None:
        updates.append("contact = ?")
        params.append(encrypt_field(req.contact.strip()) if req.contact.strip() else "")
    if req.address is not None:
        updates.append("address = ?")
        params.append(encrypt_field(req.address.strip()) if req.address.strip() else "")

    if updates:
        params.append(patient_id)
        con.execute(f"UPDATE patients SET {', '.join(updates)} WHERE id = ?", params)
        con.commit()

    updated = con.execute("""
        SELECT id, abha_id, name, age, gender, blood_group, contact, address, created_at
        FROM patients WHERE id = ?
    """, (patient_id,)).fetchone()

    log_user_activity(user_id, "patient_updated", f"Updated patient record for {updated[2]} ({patient_id})")

    return PatientRecord(
        id=updated[0],
        abha_id=decrypt_field(updated[1]),
        name=updated[2],
        age=updated[3],
        gender=updated[4],
        blood_group=updated[5],
        contact=decrypt_field(updated[6]) if updated[6] else None,
        address=decrypt_field(updated[7]) if updated[7] else None,
        created_at=updated[8]
    )


@router.get("/{patient_id}", response_model=PatientDetailResponse, summary="Get Patient Profile and Consultation History")
async def get_patient_detail(
    patient_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    con = get_db_connection()
    p_row = con.execute("""
        SELECT id, abha_id, name, age, gender, blood_group, contact, address, created_at, tenant_id
        FROM patients WHERE id = ?
    """, (patient_id,)).fetchone()

    if not p_row:
        raise HTTPException(status_code=404, detail=f"Patient '{patient_id}' not found.")

    if isinstance(current_user, dict) and current_user.get("role") != "admin":
        user_tenant = current_user.get("tenant_id") or "ten-community"
        if p_row[9] and p_row[9] != user_tenant:
            raise HTTPException(status_code=403, detail="Access denied. Patient belongs to another clinical tenant.")

    patient = PatientRecord(
        id=p_row[0],
        abha_id=decrypt_field(p_row[1]),
        name=p_row[2],
        age=p_row[3],
        gender=p_row[4],
        blood_group=p_row[5],
        contact=decrypt_field(p_row[6]) if p_row[6] else None,
        address=decrypt_field(p_row[7]) if p_row[7] else None,
        created_at=p_row[8]
    )

    c_rows = con.execute("""
        SELECT id, patient_id, practitioner_id, practitioner_name, encounter_id, visit_date,
               diagnosis_text, namaste_code, namaste_display, icd11_tm2_code, icd11_tm2_display,
               icd11_bio_code, icd11_bio_display, fhir_condition_id, clinical_status, verification_status, notes
        FROM consultations WHERE patient_id = ? ORDER BY visit_date DESC
    """, (patient_id,)).fetchall()

    consultations = [
        ConsultationRecord(
            id=r[0],
            patient_id=r[1],
            practitioner_id=r[2],
            practitioner_name=r[3],
            encounter_id=r[4],
            visit_date=r[5],
            diagnosis_text=r[6],
            namaste_code=r[7],
            namaste_display=r[8],
            icd11_tm2_code=r[9],
            icd11_tm2_display=r[10],
            icd11_bio_code=r[11],
            icd11_bio_display=r[12],
            fhir_condition_id=r[13],
            clinical_status=r[14],
            verification_status=r[15],
            notes=decrypt_field(r[16]) if r[16] else None
        )
        for r in c_rows
    ]

    return PatientDetailResponse(patient=patient, consultations=consultations)


@router.post("/{patient_id}/consultations", response_model=ConsultationRecord, summary="Record Consultation with Dual-Coded FHIR Condition")
async def create_consultation(
    patient_id: str,
    req: NewConsultationRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    con = get_db_connection()

    p_row = con.execute("SELECT id, name, tenant_id FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if not p_row:
        raise HTTPException(status_code=404, detail="Patient not found.")

    if isinstance(current_user, dict) and current_user.get("role") != "admin":
        if p_row[2] and p_row[2] != (current_user.get("tenant_id") or "ten-community"):
            raise HTTPException(status_code=403, detail="Access denied. Patient belongs to another clinical tenant.")

    practitioner_id = current_user["id"] if isinstance(current_user, dict) else req.practitioner_id
    practitioner_name = current_user.get("full_name") or current_user["username"] if isinstance(current_user, dict) else req.practitioner_name
    tenant_id = (current_user.get("tenant_id") if isinstance(current_user, dict) else p_row[2]) or "ten-community"

    matches = dual_coding_service.engine.search(req.term, limit=1)
    if matches:
        rec = matches[0].record
        namaste_code = rec.namaste_code
        namaste_display = rec.namaste_display
        tm2_code = rec.icd11_tm2_code
        tm2_display = rec.icd11_tm2_display
        bio_code = rec.icd11_bio_code if req.include_biomedical else None
        bio_display = rec.icd11_bio_display if req.include_biomedical else None
    else:
        namaste_code, namaste_display = "UNMAPPED", req.term
        tm2_code, tm2_display = "UNMAPPED", "Unmapped traditional condition"
        bio_code, bio_display = None, None

    dual_req = DualCodeRequest(
        term=req.term,
        patient_id=f"Patient/{patient_id}",
        encounter_id=f"Encounter/ENC-{datetime.now().strftime('%Y%m')}-{uuid.uuid4().hex[:4]}",
        clinical_status=req.clinical_status,
        verification_status=req.verification_status,
        include_biomedical=req.include_biomedical
    )
    fhir_cond = dual_coding_service.generate_dual_coded_condition(dual_req)

    cns_id = f"cns-{uuid.uuid4().hex[:6]}"
    enc_id = dual_req.encounter_id.replace("Encounter/", "")
    today_str = datetime.now().strftime("%Y-%m-%d")
    enc_notes = encrypt_field(req.notes.strip()) if (req.notes and req.notes.strip()) else ""

    con.execute("""
        INSERT INTO consultations
        (id, tenant_id, patient_id, practitioner_id, practitioner_name, encounter_id, visit_date, diagnosis_text,
         namaste_code, namaste_display, icd11_tm2_code, icd11_tm2_display, icd11_bio_code, icd11_bio_display,
         fhir_condition_id, clinical_status, verification_status, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        cns_id, tenant_id, patient_id, practitioner_id, practitioner_name, enc_id, today_str,
        f"{namaste_display} ({namaste_code})",
        namaste_code, namaste_display, tm2_code, tm2_display, bio_code, bio_display,
        fhir_cond.id, req.clinical_status, req.verification_status, enc_notes
    ))
    con.commit()

    log_audit_event(
        user_id=practitioner_id,
        user_name=practitioner_name,
        user_role=current_user.get("role", "ayush_practitioner") if isinstance(current_user, dict) else "ayush_practitioner",
        action="CONSULTATION_CREATED",
        details=f"Recorded dual-coded consultation for patient {patient_id} ({namaste_code} -> {tm2_code}).",
        entity_type="Consultation",
        entity_id=cns_id,
        tenant_id=tenant_id,
    )

    return ConsultationRecord(
        id=cns_id,
        patient_id=patient_id,
        practitioner_id=practitioner_id,
        practitioner_name=practitioner_name,
        encounter_id=enc_id,
        visit_date=today_str,
        diagnosis_text=f"{namaste_display} ({namaste_code})",
        namaste_code=namaste_code,
        namaste_display=namaste_display,
        icd11_tm2_code=tm2_code,
        icd11_tm2_display=tm2_display,
        icd11_bio_code=bio_code,
        icd11_bio_display=bio_display,
        fhir_condition_id=fhir_cond.id,
        clinical_status=req.clinical_status,
        verification_status=req.verification_status,
        notes=req.notes
    )


@router.get("/{patient_id}/fhir-bundle", summary="Export Complete ABDM FHIR R4 Patient Bundle")
async def export_patient_bundle(
    patient_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    """
    Assembles a full HL7 FHIR R4 Bundle containing Patient, Organization,
    Practitioner, Dual-Coded Conditions, and Provenance records.
    """
    detail = await get_patient_detail(patient_id, current_user=current_user)
    p = detail.patient

    bundle_id = f"bundle-abdm-{p.id}-{uuid.uuid4().hex[:6]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    patient_res: Dict[str, Any] = {
        "resourceType": "Patient",
        "id": p.id,
        "identifier": [
            {
                "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": "MR", "display": "Medical Record Number"}]},
                "system": "https://healthid.ndhm.gov.in",
                "value": p.abha_id,
            }
        ],
        "name": [{"text": p.name}],
        "gender": (p.gender or "unknown").lower(),
    }
    if p.contact:
        patient_res["telecom"] = [{"system": "phone", "value": p.contact}]
    if p.address:
        patient_res["address"] = [{"text": p.address}]

    condition_refs = [
        {"reference": f"Condition/{c.fhir_condition_id}"}
        for c in detail.consultations
    ]
    composition_entry = {
        "fullUrl": f"https://ayushbridge.org/fhir/Composition/comp-{p.id}",
        "resource": {
            "resourceType": "Composition",
            "id": f"comp-{p.id}",
            "status": "final",
            "type": {
                "coding": [
                    {
                        "system": "http://loinc.org",
                        "code": "34133-9",
                        "display": "Summary of episode note",
                    }
                ]
            },
            "subject": {"reference": f"Patient/{p.id}"},
            "date": now_iso,
            "author": [{"reference": "Organization/org-aiia"}],
            "title": f"AYUSHBridge ABDM Clinical Document for {p.name}",
            "section": [
                {
                    "title": "Dual-Coded AYUSH & ICD-11 TM2 Conditions",
                    **({"entry": condition_refs} if condition_refs else {"emptyReason": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/list-empty-reason", "code": "nilknown", "display": "Nil Known"}]}}),
                }
            ],
        },
    }

    entries = [
        composition_entry,
        # 1. Patient Resource
        {
            "fullUrl": f"https://ayushbridge.org/fhir/Patient/{p.id}",
            "resource": patient_res,
        },
        # 2. Organization Resource
        {
            "fullUrl": "https://ayushbridge.org/fhir/Organization/org-aiia",
            "resource": {
                "resourceType": "Organization",
                "id": "org-aiia",
                "name": "All India Institute of Ayurveda & Integrated Medicine",
                "alias": ["AIIA ABDM Health Facility"],
                "telecom": [{"system": "url", "value": "https://aiia.gov.in"}]
            }
        }
    ]

    # 3. Add Condition Resources
    for c in detail.consultations:
        codings = [
            {
                "system": settings.NAMASTE_SYSTEM_URI,
                "code": c.namaste_code,
                "display": c.namaste_display,
                "userSelected": True
            },
            {
                "system": settings.ICD11_TM2_SYSTEM_URI,
                "code": c.icd11_tm2_code,
                "display": c.icd11_tm2_display
            }
        ]
        if c.icd11_bio_code:
            codings.append({
                "system": settings.ICD11_BIO_SYSTEM_URI,
                "code": c.icd11_bio_code,
                "display": c.icd11_bio_display
            })

        cond_res: Dict[str, Any] = {
            "resourceType": "Condition",
            "id": c.fhir_condition_id,
            "meta": {"profile": [settings.NRCES_CONDITION_PROFILE]},
            "clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": c.clinical_status}]},
            "verificationStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status", "code": c.verification_status}]},
            "code": {
                "coding": codings,
                "text": f"{c.namaste_display} (TM2: {c.icd11_tm2_display})"
            },
            "subject": {"reference": f"Patient/{p.id}"},
            "recordedDate": c.visit_date,
        }
        if c.notes:
            cond_res["note"] = [{"text": c.notes}]

        entries.append({
            "fullUrl": f"https://ayushbridge.org/fhir/Condition/{c.fhir_condition_id}",
            "resource": cond_res,
        })

    # 4. Provenance Resource
    entries.append({
        "fullUrl": f"https://ayushbridge.org/fhir/Provenance/prov-{p.id}",
        "resource": {
            "resourceType": "Provenance",
            "id": f"prov-{p.id}",
            "target": [{"reference": f"Patient/{p.id}"}],
            "recorded": now_iso,
            "activity": {
                "coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-DocumentCompletion", "code": "AU", "display": "authenticated"}]
            },
            "agent": [
                {
                    "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/provenance-participant-type", "code": "author"}]},
                    "who": {"display": "AYUSHBridge Automated Dual-Coding Engine v1.0.0"}
                }
            ]
        }
    })

    return {
        "resourceType": "Bundle",
        "id": bundle_id,
        "type": "document",
        "timestamp": now_iso,
        "total": len(entries),
        "entry": entries
    }


def _check_patient_tenant_access(patient_id: str, current_user: Optional[Dict[str, Any]]) -> str:
    con = get_db_connection()
    row = con.execute("SELECT id, tenant_id FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Patient '{patient_id}' not found.")
    user_tenant = (current_user.get("tenant_id") if isinstance(current_user, dict) else None) or "ten-community"
    user_role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"
    if user_role != "admin" and row[1] and row[1] != user_tenant:
        raise HTTPException(status_code=403, detail="Access denied. Patient belongs to another clinical tenant.")
    return row[1] or user_tenant


@router.get("/{patient_id}/documents", summary="List Patient Uploaded PDFs & Images")
async def list_patient_documents(
    patient_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    tenant_id = _check_patient_tenant_access(patient_id, current_user)
    role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"
    user_id = (current_user.get("id") if isinstance(current_user, dict) else None) or "usr-001"
    docs = list_documents(tenant_id=tenant_id, role=role, patient_id=patient_id, user_id=user_id)
    return {"patient_id": patient_id, "documents": docs, "total": len(docs)}


@router.post("/{patient_id}/documents", summary="Upload Patient PDF or Medical Image (Auto OCR + Coding)")
async def upload_patient_document(
    patient_id: str,
    file: UploadFile = File(...),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    patient_tenant = _check_patient_tenant_access(patient_id, current_user)
    user_id = (current_user.get("id") if isinstance(current_user, dict) else None) or "usr-001"
    user_name = (
        (current_user.get("full_name") or current_user.get("username"))
        if isinstance(current_user, dict)
        else "Clinician"
    )
    user_role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"

    raw_bytes = await file.read()
    try:
        doc = save_and_process_document(
            filename=file.filename or "patient_report.pdf",
            raw_bytes=raw_bytes,
            content_type=file.content_type or "",
            tenant_id=patient_tenant,
            user_id=user_id,
            patient_id=patient_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    log_user_activity(user_id, "patient_document_uploaded", f"Uploaded {doc['filename']} for patient {patient_id}")
    log_audit_event(
        user_id=user_id,
        user_name=user_name,
        user_role=user_role,
        action="PATIENT_DOCUMENT_UPLOADED",
        details=f"Uploaded and OCR-indexed {doc['filename']} ({doc['extraction_method']}) for patient {patient_id}.",
        entity_type="PatientDocument",
        entity_id=doc["id"],
        tenant_id=patient_tenant,
    )
    return {"status": "success", "document": doc}


@router.get("/{patient_id}/documents/{doc_id}", summary="Get Extracted Text & Detected Codes for Patient Document")
async def get_patient_document_detail(
    patient_id: str,
    doc_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    tenant_id = _check_patient_tenant_access(patient_id, current_user)
    role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"
    user_id = (current_user.get("id") if isinstance(current_user, dict) else None) or "usr-001"
    try:
        doc = get_document_by_id(doc_id, tenant_id=tenant_id, role=role, user_id=user_id, include_text=True)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if not doc or doc.get("patient_id") != patient_id:
        raise HTTPException(status_code=404, detail="Patient document not found.")
    return {"document": doc}


@router.get("/{patient_id}/documents/{doc_id}/file", summary="Download/View Original Patient PDF or Image")
async def download_patient_document_file(
    patient_id: str,
    doc_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    tenant_id = _check_patient_tenant_access(patient_id, current_user)
    role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"
    user_id = (current_user.get("id") if isinstance(current_user, dict) else None) or "usr-001"
    try:
        doc = get_document_by_id(doc_id, tenant_id=tenant_id, role=role, user_id=user_id, include_text=False)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if not doc or doc.get("patient_id") != patient_id:
        raise HTTPException(status_code=404, detail="Patient document not found.")

    project_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    abs_path = os.path.join(project_root, doc["storage_path"])
    if not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail="Stored document binary file missing.")
    return FileResponse(abs_path, media_type=doc["content_type"], filename=doc["filename"])


@router.delete("/{patient_id}/documents/{doc_id}", summary="Delete Patient Document")
async def remove_patient_document(
    patient_id: str,
    doc_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    tenant_id = _check_patient_tenant_access(patient_id, current_user)
    role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"
    user_id = (current_user.get("id") if isinstance(current_user, dict) else None) or "usr-001"
    try:
        deleted = delete_document_by_id(
            doc_id, tenant_id=tenant_id, role=role, user_id=user_id, patient_id=patient_id
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if not deleted:
        raise HTTPException(status_code=404, detail="Patient document not found.")
    return {"status": "success", "deleted_id": doc_id}


@router.put("/{patient_id}/consultations/{cns_id}", response_model=ConsultationRecord, summary="Update Patient Consultation Notes or Status")
async def update_consultation(
    patient_id: str,
    cns_id: str,
    req: UpdateConsultationRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    from backend.data.healthcare_db import ensure_runtime_schema
    ensure_runtime_schema()
    patient_tenant = _check_patient_tenant_access(patient_id, current_user)
    con = get_db_connection()
    row = con.execute("SELECT id FROM consultations WHERE id = ? AND patient_id = ?", (cns_id, patient_id)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Consultation '{cns_id}' not found for patient '{patient_id}'.")

    updates = []
    params: List[Any] = []
    if req.clinical_status and req.clinical_status.strip():
        updates.append("clinical_status = ?")
        params.append(req.clinical_status.strip().lower())
    if req.verification_status and req.verification_status.strip():
        updates.append("verification_status = ?")
        params.append(req.verification_status.strip().lower())
    if req.notes is not None:
        updates.append("notes = ?")
        params.append(encrypt_field(req.notes.strip()) if req.notes.strip() else "")
    updates.append("updated_at = ?")
    params.append(datetime.now(timezone.utc).isoformat())
    params.extend([cns_id, patient_id])

    con.execute(f"UPDATE consultations SET {', '.join(updates)} WHERE id = ? AND patient_id = ?", params)
    con.commit()

    updated = con.execute("""
        SELECT id, patient_id, practitioner_id, practitioner_name, encounter_id, visit_date,
               diagnosis_text, namaste_code, namaste_display, icd11_tm2_code, icd11_tm2_display,
               icd11_bio_code, icd11_bio_display, fhir_condition_id, clinical_status, verification_status, notes
        FROM consultations WHERE id = ?
    """, (cns_id,)).fetchone()
    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user.get("full_name") or current_user["username"],
        user_role=current_user["role"],
        action="CONSULTATION_UPDATED",
        details=f"Updated consultation {cns_id} for patient {patient_id}.",
        entity_type="Consultation",
        entity_id=cns_id,
        tenant_id=patient_tenant,
    )
    return ConsultationRecord(
        id=updated[0], patient_id=updated[1], practitioner_id=updated[2], practitioner_name=updated[3],
        encounter_id=updated[4], visit_date=updated[5], diagnosis_text=updated[6],
        namaste_code=updated[7], namaste_display=updated[8], icd11_tm2_code=updated[9],
        icd11_tm2_display=updated[10], icd11_bio_code=updated[11], icd11_bio_display=updated[12],
        fhir_condition_id=updated[13], clinical_status=updated[14], verification_status=updated[15],
        notes=decrypt_field(updated[16]) if updated[16] else None,
    )


@router.post("/{patient_id}/archive", summary="Safely Archive Patient Record (Non-Destructive)")
async def archive_patient(
    patient_id: str,
    archived: bool = Query(True),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    from backend.data.healthcare_db import ensure_runtime_schema
    ensure_runtime_schema()
    patient_tenant = _check_patient_tenant_access(patient_id, current_user)
    con = get_db_connection()
    con.execute("UPDATE patients SET is_archived = ? WHERE id = ?", (1 if archived else 0, patient_id))
    con.commit()
    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user.get("full_name") or current_user["username"],
        user_role=current_user["role"],
        action="PATIENT_ARCHIVED" if archived else "PATIENT_UNARCHIVED",
        details=f"Set archive status={archived} for patient {patient_id}.",
        entity_type="Patient",
        entity_id=patient_id,
        tenant_id=patient_tenant,
    )
    return {"status": "success", "patient_id": patient_id, "is_archived": archived}


@router.delete("/{patient_id}", summary="Delete Patient Record (Admin + Explicit Confirm Required)")
async def delete_patient_record(
    patient_id: str,
    confirm: bool = Query(False, description="Explicit confirmation required to delete patient record"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Only administrators may permanently delete patient records; clinicians may archive them.")
    if not confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation required (?confirm=true) to permanently delete a patient record.")
    patient_tenant = _check_patient_tenant_access(patient_id, current_user)
    con = get_db_connection()
    con.execute("DELETE FROM consultations WHERE patient_id = ?", (patient_id,))
    con.execute("DELETE FROM patient_documents WHERE patient_id = ?", (patient_id,))
    con.execute("DELETE FROM patients WHERE id = ?", (patient_id,))
    con.commit()
    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user.get("full_name") or current_user["username"],
        user_role=current_user["role"],
        action="PATIENT_DELETED",
        details=f"Admin permanently deleted patient {patient_id}.",
        entity_type="Patient",
        entity_id=patient_id,
        tenant_id=patient_tenant,
    )
    return {"status": "success", "deleted_id": patient_id}
