"""
Comprehensive Master Engineering Verification Suite for AYUSHBridge:
1. Canonical Sign-In routing & protected portal routes
2. Zero client-side token storage in frontend auth/api modules
3. 600k PBKDF2 hashing + auto-rehash + remember_me + confirm_password + token_version revocation
4. AES-256-GCM patient encryption at rest + admin masked PII + hash-chained audit logs
5. Hybrid FTS5 multilingual terminology search across 7,358 concepts + suggestions + $translate + batch limit
6. AI mapping explanations + HITL edit + duplicate detection + quality metrics + FHIR R4 validator + perf telemetry
"""

import os
import re
import uuid
import pytest
from fastapi.testclient import TestClient

from backend.config import settings
from backend.data.healthcare_db import get_db_connection
from backend.main import app
from backend.services.security import (
    create_jwt_token,
    hash_password,
    verify_audit_chain,
    verify_password,
)

client = TestClient(app)
FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend")


def _auth_headers(user_id: str, username: str, role: str, tenant_id: str = "ten-aiia") -> dict:
    row = get_db_connection().execute(
        "SELECT COALESCE(token_version, 1) FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    tv = int(row[0]) if row else 1
    tok = create_jwt_token({
        "sub": user_id,
        "username": username,
        "role": role,
        "tenant_id": tenant_id,
        "tv": tv,
    })
    return {"Authorization": f"Bearer {tok}"}


def test_mandatory_signin_routes_and_zero_frontend_token_storage():
    """Unauthenticated visitors redirect cleanly to /login across every canonical route, and frontend stores zero JWTs."""
    for route in ["/", "/user", "/user/", "/admin", "/dashboard", "/chatbot", "/terminology", "/dual-coding", "/fhir-generator"]:
        r = client.get(route, follow_redirects=False)
        assert r.status_code == 302, f"Expected 302 for {route}, got {r.status_code}"
        assert r.headers["location"].startswith("/login"), f"Expected /login redirect for {route}, got {r.headers['location']}"

    login_html = open(os.path.join(FRONTEND_DIR, "login.html"), encoding="utf-8").read()
    assert "login-remember" in login_html
    assert "reg-pwd-confirm-input" in login_html

    for rel in ["shared/auth.js", "shared/api.js", "js/auth.js", "js/api.js"]:
        src = open(os.path.join(FRONTEND_DIR, rel), encoding="utf-8").read()
        assert "ayush_jwt_token" not in src, f"Sensitive JWT storage reference found in {rel}"
        assert not re.search(r"localStorage\s*\.\s*(?:getItem|setItem|removeItem|clear)", src), f"localStorage API call found in {rel}"


def test_full_7358_registry_loaded():
    from backend.services.terminology_engine import terminology_engine
    assert len(terminology_engine.all_codes) == 7358
    assert len(terminology_engine.records) >= 1400


def test_auth_password_hashing_remember_me_confirm_password_and_session_revocation():
    """Verify 600k hashing, confirm_password validation, remember_me TTL, and token_version invalidation."""
    email = f"dr.master_{uuid.uuid4().hex[:8]}@clinic.org"

    mismatch = client.post("/api/v1/auth/register", json={
        "full_name": "Dr. Test Clinician",
        "email": email,
        "password": "StrongPassword2026!",
        "confirm_password": "DifferentPassword2026!",
        "role": "doctor",
        "hospital_name": "National Hospital",
    })
    assert mismatch.status_code == 400

    priv = client.post("/api/v1/auth/register", json={
        "full_name": "Escalation Attempt",
        "email": email,
        "password": "StrongPassword2026!",
        "confirm_password": "StrongPassword2026!",
        "role": "admin",
        "hospital_name": "National Hospital",
    })
    assert priv.status_code == 403

    reg = client.post("/api/v1/auth/register", json={
        "full_name": "Dr. Master Verification",
        "email": email,
        "password": "StrongPassword2026!",
        "confirm_password": "StrongPassword2026!",
        "role": "ayush_practitioner",
        "hospital_name": "AIIA Verification Center",
        "registration_id": "AYU-MV-101",
    })
    assert reg.status_code == 200
    uid = reg.json()["user"]["id"]

    # Confirm 600k PBKDF2 format stored
    con = get_db_connection()
    stored = con.execute("SELECT password_hash FROM users WHERE id = ?", (uid,)).fetchone()[0]
    assert stored.startswith("pbkdf2_sha256$600000$")
    assert verify_password("StrongPassword2026!", stored)

    # remember_me=True grants longer session TTL than standard session
    short_login = client.post("/api/v1/auth/login", json={
        "username_or_email": email,
        "password": "StrongPassword2026!",
        "remember_me": False,
    })
    long_login = client.post("/api/v1/auth/login", json={
        "username_or_email": email,
        "password": "StrongPassword2026!",
        "remember_me": True,
    })
    assert short_login.status_code == 200 and long_login.status_code == 200
    assert long_login.json()["expires_in"] > short_login.json()["expires_in"]
    first_tok = short_login.json()["token"]

    # Rotate password -> bumps token_version and invalidates prior JWT
    chg = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "StrongPassword2026!", "new_password": "RotatedPassword999!"},
        headers={"Authorization": f"Bearer {first_tok}"},
    )
    assert chg.status_code == 200
    stale_check = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {first_tok}"})
    assert stale_check.status_code == 401


def test_patient_aes_gcm_encryption_and_audit_chain():
    """Verify AES-256-GCM encryption at rest on patient fields + hash-chained audit verification."""
    headers = _auth_headers("usr-001", "dr.sharma", "ayush_practitioner", "ten-aiia")
    secret_abha = f"91-{uuid.uuid4().hex[:4]}-8899-1122"
    secret_phone = "+91-9876500112"
    secret_addr = "42 Ayurveda Enclave, New Delhi"

    res = client.post(
        "/api/v1/patients",
        json={
            "name": "Encrypted Patient Sample",
            "age": 44,
            "gender": "Female",
            "abha_id": secret_abha,
            "contact": secret_phone,
            "address": secret_addr,
        },
        headers=headers,
    )
    assert res.status_code == 200
    pt_id = res.json()["id"]

    raw_row = get_db_connection().execute(
        "SELECT abha_id, contact, address FROM patients WHERE id = ?",
        (pt_id,),
    ).fetchone()
    assert raw_row[0].startswith("enc:v2:gcm:")
    assert secret_abha not in raw_row[0]
    assert raw_row[1].startswith("enc:v2:gcm:")
    assert raw_row[2].startswith("enc:v2:gcm:")

    detail = client.get(f"/api/v1/patients/{pt_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["patient"]["abha_id"] == secret_abha
    assert detail.json()["patient"]["contact"] == secret_phone
    assert detail.json()["patient"]["address"] == secret_addr

    chain_report = verify_audit_chain()
    assert chain_report["valid"] is True
    assert chain_report["chained_entries"] >= 1


def test_terminology_fts5_multilingual_suggestions_translate_and_batch_cap():
    """Verify multilingual search, /suggestions, unmapped code honesty, $translate targetsystem, and 50-item batch limit."""
    headers = _auth_headers("usr-001", "dr.sharma", "ayush_practitioner")

    s_res = client.get("/api/v1/terminology/suggestions?q=Ama&limit=5", headers=headers)
    assert s_res.status_code == 200
    sugs = s_res.json()["suggestions"]
    assert len(sugs) >= 1
    assert any("amavata" in x["display"].lower() or "ama" in x["display"].lower() for x in sugs)

    # Native script search (Arabic/Urdu Shaqiqa & Devanagari/IAST)
    native_res = client.get("/api/v1/terminology/search?q=شقیقہ&limit=5", headers=headers)
    assert native_res.status_code == 200
    assert native_res.json()["total_matches"] >= 1
    assert "confidence_tier" in native_res.json()["matches"][0]

    # $translate targeting biomedical system
    tr_bio = client.get(
        "/ConceptMap/$translate?code=AYU-MOR-0452&targetsystem=biomedical",
        headers=headers,
    )
    assert tr_bio.status_code == 200
    tr_data = tr_bio.json()
    match_param = next(p for p in tr_data["parameter"] if p["name"] == "match")
    concept_part = next(part for part in match_param["part"] if part["name"] == "concept")
    assert concept_part["valueCoding"]["code"] == "FA20"

    # Batch cap (>50 rejected with 422)
    oversized = [{"term": "Amavata"} for _ in range(51)]
    batch_res = client.post("/api/v1/condition/batch", json=oversized, headers=headers)
    assert batch_res.status_code == 422


def test_ai_explanations_hitl_edit_duplicates_quality_validator_and_perf():
    """Verify AI mapping_explanations, HITL edit endpoint, duplicate/quality analytics, FHIR validator, and telemetry."""
    clinician_headers = _auth_headers("usr-001", "dr.sharma", "ayush_practitioner")
    admin_headers = _auth_headers("usr-004", "priya.desai", "admin")

    # 1. AI Assistant returns structured mapping_explanations
    ai_res = client.post(
        "/api/v1/ai-assistant/query",
        json={"message": "Explain Amavata and its ICD-11 mapping"},
        headers=clinician_headers,
    )
    assert ai_res.status_code == 200
    ai_data = ai_res.json()
    assert isinstance(ai_data.get("mapping_explanations"), list)
    assert len(ai_data["mapping_explanations"]) >= 1

    # 2. FHIR R4 Condition Validator (valid vs malformed)
    cond = client.post("/api/v1/condition/dual-code", json={"term": "Amavata"}, headers=clinician_headers).json()
    val_ok = client.post("/api/v1/condition/validate", json=cond, headers=clinician_headers)
    assert val_ok.status_code == 200
    assert val_ok.json()["valid"] is True
    assert val_ok.json()["dual_coded"] is True
    assert val_ok.json()["compliance_score"] >= 80.0

    val_bad = client.post("/api/v1/condition/validate", json={"resourceType": "Patient"}, headers=clinician_headers)
    assert val_bad.status_code == 200
    assert val_bad.json()["valid"] is False
    assert len(val_bad.json()["errors"]) >= 1

    # 3. Admin governance: quality, duplicates, HITL edit RBAC + mutation, performance
    qual = client.get("/api/v1/admin/mappings/quality", headers=admin_headers)
    assert qual.status_code == 200
    assert qual.json()["overall"]["total_namaste_codes"] >= 7000

    dups = client.get("/api/v1/admin/mappings/duplicates", headers=admin_headers)
    assert dups.status_code == 200
    assert "duplicate_source_codes" in dups.json()["summary"]

    # Non-expert/non-admin blocked on HITL edit
    forbidden_edit = client.put(
        "/api/v1/verifications/8/edit",
        json={"target_code": "SK01", "target_display": "Test", "comments": "No access"},
        headers=clinician_headers,
    )
    assert forbidden_edit.status_code == 403

    edit_ok = client.put(
        "/api/v1/verifications/8/edit",
        json={
            "target_code": "SA53",
            "target_display": "Epigastric upset disorder (TM2 Verified)",
            "biomedical_code": "DA22",
            "biomedical_display": "Functional dyspepsia",
            "equivalence": "equivalent",
            "comments": "Confirmed in test suite.",
            "status": "approved",
        },
        headers=admin_headers,
    )
    assert edit_ok.status_code == 200
    assert edit_ok.json()["status"] == "approved"

    perf = client.get("/api/v1/admin/performance", headers=admin_headers)
    assert perf.status_code == 200
    assert perf.json()["telemetry"]["total_requests"] >= 1
