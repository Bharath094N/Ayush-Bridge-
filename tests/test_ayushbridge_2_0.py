"""
Comprehensive Test Suite for AYUSHBridge 2.0 (Patient Health Companion,
AI Skin & Rash Analyzer, Body Map & Symptom Checker, Medical Report Analyzer,
Clinician Shared-Intake Isolation, PWA, and Public Configuration).
"""

import io
import uuid
import pytest
from PIL import Image, ImageDraw
from fastapi.testclient import TestClient

from backend.main import app
from backend.services.report_analyzer_service import (
    analyze_uploaded_medical_report,
    extract_structured_lab_values,
)
from backend.services import skin_vision_service


client = TestClient(app)


def _register_patient(suffix: str = "") -> dict:
    tag = suffix or uuid.uuid4().hex[:6]
    email = f"patient.{tag}@example.org"
    res = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": f"Test Patient {tag}",
            "email": email,
            "password": "StrongPassword!123",
            "confirm_password": "StrongPassword!123",
            "role": "patient",
            "preferred_language": "en",
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    return {
        "email": email,
        "token": data["token"],
        "user": data["user"],
        "headers": {"Authorization": f"Bearer {data['token']}"},
    }


def _register_clinician(role: str = "doctor") -> dict:
    tag = uuid.uuid4().hex[:6]
    email = f"clinician.{tag}@hospital.org"
    res = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": f"Dr. Clinician {tag}",
            "email": email,
            "password": "StrongPassword!123",
            "confirm_password": "StrongPassword!123",
            "role": role,
            "hospital_name": "National AYUSH Clinic",
            "registration_id": f"REG-{tag}",
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    return {
        "email": email,
        "token": data["token"],
        "user": data["user"],
        "headers": {"Authorization": f"Bearer {data['token']}"},
    }


def _make_png_bytes(width: int = 320, height: int = 320, color=(205, 160, 145), draw_detail: bool = True) -> bytes:
    img = Image.new("RGB", (width, height), color)
    if draw_detail:
        d = ImageDraw.Draw(img)
        for x in range(40, width - 40, 22):
            for y in range(40, height - 40, 22):
                d.ellipse((x, y, x + 10, y + 10), fill=(185, 65, 65), outline=(90, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. Patient Registration, Routing, Public Config & PWA Routes
# ---------------------------------------------------------------------------
def test_patient_registration_and_protected_routes():
    # Unauthenticated visitor -> 302 redirect to /login
    r_anon = client.get("/patient", follow_redirects=False)
    assert r_anon.status_code == 302
    assert "/login" in r_anon.headers["location"]

    # Register patient -> receives /patient default redirect & cannot self-assign admin
    res_admin_try = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Evil Actor",
            "email": f"evil.{uuid.uuid4().hex[:6]}@example.org",
            "password": "StrongPassword!123",
            "confirm_password": "StrongPassword!123",
            "role": "admin",
        },
    )
    assert res_admin_try.status_code == 403

    pat = _register_patient()
    assert pat["user"]["role"] == "patient"

    r_dash = client.get("/api/v1/patient-portal/dashboard", headers=pat["headers"])
    assert r_dash.status_code == 200
    dash = r_dash.json()
    assert dash["patient_profile"] is not None
    assert dash["emergency_helpline"] == "112"


def test_pwa_legal_and_public_config_endpoints():
    r_pub = client.get("/api/v1/public-config")
    assert r_pub.status_code == 200
    assert "emergency_helpline" in r_pub.json()

    r_man = client.get("/manifest.json")
    assert r_man.status_code == 200
    assert r_man.json()["display"] == "standalone"

    r_sw = client.get("/sw.js")
    assert r_sw.status_code == 200
    assert "ayushbridge-static" in r_sw.text

    assert client.get("/privacy").status_code == 200
    assert client.get("/terms").status_code == 200


# ---------------------------------------------------------------------------
# 2. AI Skin & Rash Analyzer (Emergency, Quality Gate, Unconfigured, Mocked AI & Privacy)
# ---------------------------------------------------------------------------
def test_skin_emergency_screening_bypasses_wait():
    pat = _register_patient("em")
    res = client.post(
        "/api/v1/patient-portal/skin-assessments",
        headers=pat["headers"],
        data={
            "body_area": "Face / Neck",
            "duration_text": "1 hour",
            "breathing_difficulty": "true",
            "tongue_or_throat_swelling": "true",
            "consent_external_vision": "true",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "emergency"
    assert body["urgency_level"] == "emergency"
    assert "112" in body["emergency_action"]


def test_skin_poor_image_quality_triggers_retake_prompt():
    pat = _register_patient("blur")
    dark_flat_png = _make_png_bytes(width=120, height=120, color=(8, 8, 8), draw_detail=False)
    res = client.post(
        "/api/v1/patient-portal/skin-assessments",
        headers=pat["headers"],
        data={"body_area": "Forearm / Arm", "consent_external_vision": "true"},
        files={"images": ("blurry.png", dark_flat_png, "image/png")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "retake_requested"
    assert len(body["images"][0]["quality_issues"]) >= 1


def test_skin_unconfigured_vision_ai_honestly_reports_unavailable(monkeypatch):
    pat = _register_patient("nokey")
    monkeypatch.setenv("VISION_AI_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("VISION_AI_PROVIDER", "gemini")
    monkeypatch.setattr(skin_vision_service.settings, "VISION_AI_API_KEY", "")
    monkeypatch.setattr(skin_vision_service.settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(skin_vision_service.settings, "VISION_AI_PROVIDER", "gemini")

    clear_png = _make_png_bytes()
    res = client.post(
        "/api/v1/patient-portal/skin-assessments",
        headers=pat["headers"],
        data={"body_area": "Forearm / Arm", "itching": "true", "consent_external_vision": "true"},
        files={"images": ("rash.png", clear_png, "image/png")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "configuration_required"
    assert body["possible_conditions"] == []
    assert "unavailable" in body["confidence_note"].lower()


def test_skin_mocked_vision_success_and_consent_isolation(monkeypatch):
    pat1 = _register_patient("owner")
    pat2 = _register_patient("other")
    doc = _register_clinician("doctor")

    async def fake_vision_call(images, prompt):
        return (
            {
                "image_clarity_sufficient": True,
                "clarity_feedback": "Clear well-lit skin surface.",
                "visible_findings": {"summary": "Localized erythematous papules and dry scaling plaques"},
                "possible_conditions": [
                    {"name": "Contact dermatitis (candidate possibility)", "confidence": "moderate", "why_relevant": "Redness with itching"}
                ],
                "alternative_explanations": [{"name": "Eczema flare", "note": "Requires clinical exam"}],
                "warning_signs": ["Fever or purulent drainage"],
                "recommended_next_steps": ["Consult a dermatologist for confirmation"],
                "urgency_level": "routine",
                "urgency_explanation": "No systemic red flags reported.",
                "doctor_followup_questions": ["Should patch testing be performed?"],
                "confidence_note": "Preliminary visual observation only; not a confirmed diagnosis.",
            },
            "gemini",
            "gemini-2.5-flash",
            None,
        )

    monkeypatch.setattr(skin_vision_service, "_call_vision_model", fake_vision_call)
    clear_png = _make_png_bytes()
    res = client.post(
        "/api/v1/patient-portal/skin-assessments",
        headers=pat1["headers"],
        data={"body_area": "Hand / Fingers", "itching": "true", "consent_external_vision": "true"},
        files={"images": ("hand.png", clear_png, "image/png")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "completed"
    asmt_id = body["id"]
    img_id = body["images"][0]["id"]
    img_url = f"/api/v1/patient-portal/skin-assessments/{asmt_id}/image/{img_id}"

    # Owner can view image; other patient and unshared doctor are blocked with 403
    assert client.get(img_url, headers=pat1["headers"]).status_code == 200
    assert client.get(img_url, headers=pat2["headers"]).status_code == 403
    assert client.get(img_url, headers=doc["headers"]).status_code == 403

    # Doctor cannot see unshared assessment in shared intake
    shared_before = client.get("/api/v1/patient-portal/doctor/shared-records", headers=doc["headers"]).json()
    assert all(item["id"] != asmt_id for item in shared_before["shared_skin_assessments"])

    # Patient approves sharing -> Doctor sees it & adds clinical review note
    assert client.post(f"/api/v1/patient-portal/skin-assessments/{asmt_id}/share?shared=true", headers=pat1["headers"]).status_code == 200
    assert client.get(img_url, headers=doc["headers"]).status_code == 200
    shared_after = client.get("/api/v1/patient-portal/doctor/shared-records", headers=doc["headers"]).json()
    assert any(item["id"] == asmt_id for item in shared_after["shared_skin_assessments"])

    rev = client.post(
        f"/api/v1/patient-portal/doctor/skin-assessments/{asmt_id}/review",
        headers=doc["headers"],
        json={"notes": "Likely irritant contact dermatitis on dorsal hand; advise in-person review."},
    )
    assert rev.status_code == 200
    assert rev.json()["doctor_reviewed"] is True


# ---------------------------------------------------------------------------
# 3. Symptom Checker, Body Map & Multilingual AI Health Assistant
# ---------------------------------------------------------------------------
def test_symptom_checker_body_map_and_multilingual_chat():
    pat = _register_patient("sym")

    cat = client.get("/api/v1/patient-portal/body-map-catalog", headers=pat["headers"]).json()
    assert len(cat["regions"]) == 14
    assert "hi" in cat["languages"]

    sym_res = client.post(
        "/api/v1/patient-portal/symptom-assessments",
        headers=pat["headers"],
        json={
            "body_regions": ["head", "eyes"],
            "symptoms": ["Headache", "Fatigue"],
            "duration_text": "3 days",
            "severity": "moderate",
            "frequency": "intermittent",
            "language": "en",
        },
    )
    assert sym_res.status_code == 200
    assert sym_res.json()["urgency_level"] in ("routine", "prompt", "emergency")
    assert len(sym_res.json()["doctor_questions"]) >= 2

    chat_hi = client.post(
        "/api/v1/patient-portal/health-chat",
        headers=pat["headers"],
        json={"question": "Why am I having frequent headaches?", "language": "hi"},
    )
    assert chat_hi.status_code == 200
    cbody = chat_hi.json()
    assert cbody["language"] == "hi"
    assert "structured" in cbody
    assert "what_reported" in cbody["structured"]
    assert "warning_signs" in cbody["structured"]


# ---------------------------------------------------------------------------
# 4. Medical Report Analyzer (Printed Reference Ranges & Radiology Disclaimer)
# ---------------------------------------------------------------------------
def test_medical_report_parser_and_imaging_limitation():
    sample_cbc = (
        "Complete Blood Count (CBC)\n"
        "Hemoglobin: 10.2 g/dL (Reference Range: 12.0 - 15.5)\n"
        "Total WBC Count: 7200 /uL (Ref: 4000 - 11000)\n"
        "Fasting Glucose: 148 mg/dL (70 - 99)\n"
        "Vitamin B12: 320 pg/mL\n"
    )
    labs = extract_structured_lab_values(sample_cbc)
    by_name = {l["test_name"]: l for l in labs}
    assert by_name["Hemoglobin (Hb)"]["status"] == "low"
    assert by_name["Total WBC Count"]["status"] == "normal"
    assert by_name["Fasting Blood Glucose (FBS)"]["status"] == "high"
    # Never invents missing range for Vitamin B12
    assert by_name["Vitamin B12"]["status"] == "range_not_printed"

    xray_doc = {
        "filename": "chest_xray_scan.pdf",
        "extracted_text": "Radiology Chest X-Ray PA View Impression: Clear lung fields.",
        "detected_codes": [],
    }
    xray_analysis = analyze_uploaded_medical_report(xray_doc)
    assert xray_analysis["is_imaging_report"] is True
    assert any("X-Ray, CT, MRI, or ultrasound" in lim for lim in xray_analysis["limitations"])


# ---------------------------------------------------------------------------
# 5. Vitals, Allergies, Meds, Appointments, Reminders, Export & Isolation
# ---------------------------------------------------------------------------
def test_patient_records_crud_and_cross_user_isolation():
    pat1 = _register_patient("crud1")
    pat2 = _register_patient("crud2")
    doc = _register_clinician("ayush_practitioner")

    m = client.post(
        "/api/v1/patient-portal/measurements",
        headers=pat1["headers"],
        json={"metric_type": "blood_pressure", "value_numeric": 124, "value_secondary": 82, "unit": "mmHg"},
    )
    assert m.status_code == 201
    mid = m.json()["id"]

    # Pat2 cannot delete Pat1 measurement
    assert client.delete(f"/api/v1/patient-portal/measurements/{mid}", headers=pat2["headers"]).status_code == 403

    # Allergy, Medication, Reminder, Appointment
    assert client.post("/api/v1/patient-portal/allergies", headers=pat1["headers"], json={"allergen": "Peanuts"}).status_code == 201
    assert client.post("/api/v1/patient-portal/medications", headers=pat1["headers"], json={"medication_name": "Metformin", "dosage": "500mg"}).status_code == 201
    rem = client.post("/api/v1/patient-portal/reminders", headers=pat1["headers"], json={"title": "Check BP", "due_at": "2026-12-20T09:00"}).json()
    assert client.patch(f"/api/v1/patient-portal/reminders/{rem['id']}/toggle", headers=pat1["headers"]).json()["is_completed"] is True

    apt = client.post(
        "/api/v1/patient-portal/appointments",
        headers=pat1["headers"],
        json={"doctor_id": doc["user"]["id"], "appointment_date": "2026-12-21T10:30", "reason": "Skin check follow-up"},
    )
    assert apt.status_code == 201

    # Summary + Export
    summary = client.post("/api/v1/patient-portal/doctor-summaries", headers=pat1["headers"], json={"approve_for_sharing": True})
    assert summary.status_code == 200
    assert summary.json()["patient_approved"] is True

    exp = client.get("/api/v1/patient-portal/export-my-data", headers=pat1["headers"])
    assert exp.status_code == 200
    assert "ayushbridge_export" in exp.json()
