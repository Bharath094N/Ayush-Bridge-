"""
AYUSHBridge Phase 4 & Phase 5 Verification Tests:
- Gemini-Style AI Assistant (/query, /stream SSE, rename session, pagination, feedback)
- Mapping Explanation with authoritative verification status
- Smart Navigation (verified routes only)
- Contextual Recommendations & Dismissal Persistence
- Saved Terminology Bookmarks, Preferences & Learning Centre
- Rate Limiting, PII Scrubbing & User Ownership Security
"""

import json
import os
import sqlite3
import uuid

from fastapi.testclient import TestClient

from backend.main import app
from backend.services.security import create_jwt_token

client = TestClient(app)


def _headers(user_id: str, username: str, role: str, tenant_id: str = "ten-aiia"):
    token = create_jwt_token({
        "sub": user_id,
        "username": username,
        "role": role,
        "tenant_id": tenant_id,
    })
    return {"Authorization": f"Bearer {token}"}


def test_user_auth_and_admin_auth():
    """Verify user login, new user registration, and admin login all work intact."""
    unique_email = f"dr.v2_{uuid.uuid4().hex[:8]}@clinic.org"
    reg = client.post("/api/v1/auth/register", json={
        "full_name": "Dr. PhaseFive Tester",
        "email": unique_email,
        "password": "password123",
        "role": "ayush_practitioner",
        "hospital_name": "National Ayurveda Clinic",
        "registration_id": "AYU-TEST-99",
    })
    assert reg.status_code == 200, reg.text
    assert reg.json()["token"].startswith("ey")

    login = client.post("/api/v1/auth/login", json={
        "username_or_email": unique_email,
        "password": "password123",
    })
    assert login.status_code == 200

    admin_login = client.post("/api/v1/auth/login", json={
        "username_or_email": "admin@ayushbridge.org",
        "password": "ayushbridge2026",
    })
    assert admin_login.status_code == 200
    assert admin_login.json()["user"]["role"] == "admin"


def test_ai_assistant_stream_smart_nav_and_pii_redaction(monkeypatch):
    """Verify SSE streaming endpoint, smart navigation links, and ABHA PII redaction."""
    monkeypatch.setenv("GEMINI_API_KEY", "")  # Test reliable offline/fallback SSE stream
    headers = _headers("usr-001", "dr.sharma", "ayush_practitioner")

    res = client.post(
        "/api/v1/ai-assistant/stream",
        json={
            "message": "Where can I see my previous mappings for patient 91-4829-1049-5501?",
            "current_view": "dual-coding",
        },
        headers=headers,
    )
    assert res.status_code == 200
    assert "text/event-stream" in res.headers["content-type"]

    events = []
    for line in res.text.splitlines():
        if line.startswith("data:"):
            events.append(json.loads(line[5:].strip()))

    assert any(e.get("type") == "chunk" for e in events)
    done = next(e for e in events if e.get("type") == "done")
    assert done["session_id"]
    assert done["chat_log_id"]
    assert any(nav["view"] == "history" for nav in done["navigation_actions"])
    # Verify PII redaction stored in SQLite
    from backend.data.healthcare_db import DB_PATH
    con = sqlite3.connect(DB_PATH)
    row = con.execute("SELECT question FROM ai_chat_logs WHERE id = ?", (done["chat_log_id"],)).fetchone()
    con.close()
    assert row is not None
    assert "91-4829-1049-5501" not in row[0]
    assert "[REDACTED-ABHA]" in row[0]

    # Clean up session
    client.delete(f"/api/v1/ai-assistant/history/{done['session_id']}", headers=headers)


def test_ai_mapping_explanation_and_feedback(monkeypatch):
    """Verify 'Explain this mapping with AI' context, feedback persistence, and rename/ownership."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    headers_a = _headers("usr-001", "dr.sharma", "ayush_practitioner")
    headers_b = _headers("usr-002", "dr.mehta", "doctor", "ten-apollo")

    sess = client.post("/api/v1/ai-assistant/sessions", json={"title": "Mapping Review"}, headers=headers_a).json()
    sess_id = sess["id"]

    # Rename session
    ren = client.patch(f"/api/v1/ai-assistant/sessions/{sess_id}", json={"title": "Amavata Crosswalk Study"}, headers=headers_a)
    assert ren.status_code == 200
    assert ren.json()["title"] == "Amavata Crosswalk Study"

    # Other user cannot rename
    ren_forbidden = client.patch(f"/api/v1/ai-assistant/sessions/{sess_id}", json={"title": "Hijacked"}, headers=headers_b)
    assert ren_forbidden.status_code == 403

    # Mapping explanation query
    q_res = client.post(
        "/api/v1/ai-assistant/query",
        json={
            "message": "Explain the mapping for Amavata",
            "session_id": sess_id,
            "current_view": "search",
            "context_code": "AAA-1",
            "context_mapping": {
                "system_type": "Ayurveda",
                "source_code": "AAA-1",
                "source_display": "vAtasa~jcayaH",
                "target_code": "SR11",
                "target_display": "Accumulation of Vata pattern",
                "biomedical": "None",
                "equivalence": "equivalent",
                "confidence_display": "98% (exact_code)",
            },
        },
        headers=headers_a,
    )
    assert q_res.status_code == 200, q_res.text
    q_data = q_res.json()
    assert "Mapping Explanation" in q_data["answer"]
    assert "SR11" in q_data["answer"]
    assert q_data["chat_log_id"] is not None

    # Submit Helpful feedback
    fb = client.post(
        "/api/v1/ai-assistant/feedback",
        json={
            "session_id": sess_id,
            "chat_log_id": q_data["chat_log_id"],
            "rating": "helpful",
            "comment": "Clear explanation.",
        },
        headers=headers_a,
    )
    assert fb.status_code == 200
    assert fb.json()["feedback"]["rating"] == "helpful"

    # Paginated history check
    hist_page = client.get(f"/api/v1/ai-assistant/history/{sess_id}?page=1&page_size=5", headers=headers_a)
    assert hist_page.status_code == 200
    assert len(hist_page.json()) == 1

    client.delete(f"/api/v1/ai-assistant/history/{sess_id}", headers=headers_a)


def test_recommendations_saved_terminology_and_learning():
    """Verify contextual recommendations + dismissal, saved terminology CRUD, preferences & learning centre."""
    unique_email = f"dr.rec_{uuid.uuid4().hex[:8]}@clinic.org"
    reg = client.post("/api/v1/auth/register", json={
        "full_name": "Dr. Rec Researcher",
        "email": unique_email,
        "password": "password123",
        "role": "researcher",
        "hospital_name": "AYUSH Research Unit",
        "registration_id": "RES-REC-01",
    })
    assert reg.status_code == 200, reg.text
    uid = reg.json()["user"]["id"]
    headers = {"Authorization": f"Bearer {reg.json()['token']}"}

    recs_res = client.get("/api/v1/user/recommendations?current_view=search", headers=headers)
    assert recs_res.status_code == 200
    recs = recs_res.json()["recommendations"]
    assert len(recs) >= 1
    first_key = recs[0]["key"]

    dis_res = client.post("/api/v1/user/recommendations/dismiss", json={"rec_key": first_key}, headers=headers)
    assert dis_res.status_code == 200

    recs_after = client.get("/api/v1/user/recommendations?current_view=search", headers=headers).json()["recommendations"]
    assert all(r["key"] != first_key for r in recs_after)

    # Save terminology bookmark
    save_res = client.post("/api/v1/user/saved-terminology", json={
        "system_type": "Unani",
        "namaste_code": "A-2",
        "namaste_display": "Shaqīqa",
        "tm2_code": "SD10",
        "tm2_display": "Migraine disorder",
    }, headers=headers)
    assert save_res.status_code == 200

    list_res = client.get("/api/v1/user/saved-terminology", headers=headers)
    assert list_res.status_code == 200
    assert any(it["namaste_code"] == "A-2" for it in list_res.json()["items"])

    del_res = client.delete("/api/v1/user/saved-terminology/A-2", headers=headers)
    assert del_res.status_code == 200

    # Preferences update
    pref_res = client.put("/api/v1/user/preferences", json={"recommendations_enabled": False, "preferred_system": "Ayurveda"}, headers=headers)
    assert pref_res.status_code == 200
    assert pref_res.json()["preferences"]["recommendations_enabled"] is False
    # Recommendations hidden when disabled
    assert client.get("/api/v1/user/recommendations", headers=headers).json()["recommendations"] == []

    # Learning resources & FAQs
    learn_res = client.get("/api/v1/user/learning-resources")
    assert learn_res.status_code == 200
    assert len(learn_res.json()["modules"]) >= 4
    assert len(learn_res.json()["faqs"]) >= 4

    # Clean up temporary user
    admin_headers = _headers("usr-004", "priya.desai", "admin")
    client.delete(f"/api/v1/admin/users/{uid}?confirm=true", headers=admin_headers)


def test_ai_rate_limit_enforcement(monkeypatch):
    """Verify per-user rate limit rejects excess bursts cleanly with HTTP 429."""
    from backend.services import assistant_store

    unique_email = f"dr.rl_{uuid.uuid4().hex[:8]}@clinic.org"
    reg = client.post("/api/v1/auth/register", json={
        "full_name": "Dr. Rate Limit",
        "email": unique_email,
        "password": "password123",
        "role": "doctor",
        "hospital_name": "Rate Limit Clinic",
        "registration_id": "RL-001",
    })
    assert reg.status_code == 200, reg.text
    uid = reg.json()["user"]["id"]
    headers = {"Authorization": f"Bearer {reg.json()['token']}"}

    monkeypatch.setenv("AYUSH_ENFORCE_TEST_RATE_LIMIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setattr(assistant_store, "get_ai_runtime_settings", lambda: {
        "ai_assistant_enabled": True,
        "ai_rate_limit_per_min": 2,
        "recommendations_enabled": True,
    })

    r1 = client.post("/api/v1/ai-assistant/query", json={"message": "What is TM2?"}, headers=headers)
    r2 = client.post("/api/v1/ai-assistant/query", json={"message": "What is FHIR?"}, headers=headers)
    r3 = client.post("/api/v1/ai-assistant/query", json={"message": "Explain Amavata"}, headers=headers)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429

    admin_headers = _headers("usr-004", "priya.desai", "admin")
    client.delete(f"/api/v1/admin/users/{uid}?confirm=true", headers=admin_headers)


def test_admin_security_masking_and_safeguards():
    """Verify admin RBAC, credential masking, ABHA redaction, confirm delete, and LOGIN_FAILED auditing."""
    admin_headers = _headers("usr-004", "priya.desai", "admin")
    user_headers = _headers("usr-001", "dr.sharma", "ayush_practitioner")

    # 1. Ordinary users must be blocked from admin APIs
    for ep in ["/api/v1/admin/dashboard", "/api/v1/admin/diagnostics", "/api/v1/admin/patients", "/api/v1/admin/users"]:
        r = client.get(ep, headers=user_headers)
        assert r.status_code == 403, f"Expected 403 on {ep}, got {r.status_code}"

    # 2. Diagnostics must mask MongoDB credentials
    diag = client.get("/api/v1/admin/diagnostics", headers=admin_headers)
    assert diag.status_code == 200
    cfg_url = diag.json()["mongodb"]["configured_url"]
    if "@" in cfg_url:
        assert ":***@" in cfg_url

    # 3. Dashboard includes inactive_users and dynamic chart datasets
    dash = client.get("/api/v1/admin/dashboard", headers=admin_headers)
    assert dash.status_code == 200
    dash_data = dash.json()
    assert "inactive_users" in dash_data["metrics"]
    assert "role_distribution" in dash_data["charts"]
    assert "chatbot_daily_trends" in dash_data["charts"]
    assert "api_latency_ms" in dash_data["charts"]

    # 4. Users list never exposes password_hash
    users_res = client.get("/api/v1/admin/users", headers=admin_headers)
    assert users_res.status_code == 200
    for u in users_res.json()["users"]:
        assert "password_hash" not in u

    # 5. AI Monitoring includes feedback_stats and token_usage
    ai_mon = client.get("/api/v1/admin/ai-monitoring", headers=admin_headers)
    assert ai_mon.status_code == 200
    assert "feedback_stats" in ai_mon.json()
    assert "token_usage" in ai_mon.json()

    # 6. Patients list strips raw abha_id
    pat_res = client.get("/api/v1/admin/patients", headers=admin_headers)
    assert pat_res.status_code == 200
    for p in pat_res.json()["patients"]:
        assert "abha_id" not in p
        assert "abha_id_masked" in p

    # 7. Delete requires explicit confirm=true safeguard
    unique_email = f"dr.del_{uuid.uuid4().hex[:8]}@clinic.org"
    reg = client.post("/api/v1/auth/register", json={
        "full_name": "Dr. Delete Check",
        "email": unique_email,
        "password": "password123",
        "role": "researcher",
        "hospital_name": "Test Lab",
        "registration_id": "RES-DEL-1",
    })
    assert reg.status_code == 200
    created_uid = reg.json()["user"]["id"]

    del_unconfirmed = client.delete(f"/api/v1/admin/users/{created_uid}", headers=admin_headers)
    assert del_unconfirmed.status_code == 400

    del_confirmed = client.delete(f"/api/v1/admin/users/{created_uid}?confirm=true", headers=admin_headers)
    assert del_confirmed.status_code == 200

    # 8. Failed login logs LOGIN_FAILED audit event
    bad_login = client.post("/api/v1/auth/login", json={
        "username_or_email": f"nonexistent_{uuid.uuid4().hex[:6]}@clinic.org",
        "password": "wrongpassword",
    })
    assert bad_login.status_code == 401
    audit_res = client.get("/api/v1/admin/audit-logs?action=LOGIN_FAILED&page_size=5", headers=admin_headers)
    assert audit_res.status_code == 200
    assert any(log["action"] == "LOGIN_FAILED" for log in audit_res.json()["logs"])


def test_ai_retrieval_no_false_positives_and_transliteration(monkeypatch):
    """Verify platform/FHIR/TM2 queries avoid false-positive codes and Jwara resolves EC-3."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    headers = _headers("usr-001", "dr.sharma", "ayush_practitioner")

    for general_q in [
        "Explain how FHIR R4 represents a clinical condition.",
        "How does terminology mapping work?",
        "What is ICD-11 TM2?",
        "Explain my mapping results.",
    ]:
        r = client.post("/api/v1/ai-assistant/query", json={"message": general_q}, headers=headers)
        assert r.status_code == 200
        d = r.json()
        assert d["status"] == "success"
        assert d["suggested_codes"] == [], f"Unexpected false-positive codes for '{general_q}': {d['suggested_codes']}"
        client.delete(f"/api/v1/ai-assistant/history/{d['session_id']}", headers=headers)

    # Transliterated Jwara must match EC-3 (jvaraH -> SP51)
    r_jwara = client.post("/api/v1/ai-assistant/query", json={"message": "What is the code for Jwara?"}, headers=headers)
    assert r_jwara.status_code == 200
    jwara_data = r_jwara.json()
    assert jwara_data["status"] == "success"
    assert any(c["namaste_code"] == "EC-3" for c in jwara_data["suggested_codes"]), jwara_data["suggested_codes"]
    client.delete(f"/api/v1/ai-assistant/history/{jwara_data['session_id']}", headers=headers)


def test_gemini_stream_does_not_duplicate_on_midstream_timeout(monkeypatch):
    """Verify mid-stream ReadTimeout keeps emitted chunks instead of falling back to a second model."""
    import asyncio
    import httpx
    from backend.services import gemini_service

    calls = []

    class FakeStreamResponse:
        def __init__(self, model_name: str):
            self.status_code = 200
            self.model_name = model_name

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def raise_for_status(self):
            return None

        async def aiter_lines(self):
            yield 'data: {"candidates":[{"content":{"parts":[{"text":"Partial grounded chunk."}]}}]}'
            raise httpx.ReadTimeout("Simulated mid-stream read timeout")

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def stream(self, method, url, **kwargs):
            calls.append(url)
            return FakeStreamResponse(url)

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gemini_service.httpx, "AsyncClient", FakeAsyncClient)

    async def _collect():
        out = []
        async for evt in gemini_service.stream_grounded_gemini_response("Explain Amavata", []):
            out.append(evt)
        return out

    events = asyncio.run(_collect())
    assert len(calls) == 1
    assert len(events) == 1
    assert events[0]["text"] == "Partial grounded chunk."


def test_admin_portal_database_explorer_and_telemetry_endpoints():
    """Verify safe table access, sensitive table exclusion, dashboard error count, and API monitoring."""
    admin_headers = _headers("usr-004", "priya.desai", "admin")

    dash = client.get("/api/v1/admin/dashboard", headers=admin_headers)
    assert dash.status_code == 200
    assert "system_errors" in dash.json()["metrics"]

    tables_res = client.get("/api/v1/admin/database/tables", headers=admin_headers)
    assert tables_res.status_code == 200
    table_names = {t["table_name"] for t in tables_res.json()["tables"]}
    assert "system_settings" in table_names
    assert "user_sessions" not in table_names
    assert "revoked_tokens" not in table_names
    assert "api_keys" not in table_names

    # Blocked sensitive tables return 400
    assert client.get("/api/v1/admin/database/table/user_sessions", headers=admin_headers).status_code == 400
    assert client.get("/api/v1/admin/database/table/system_settings", headers=admin_headers).status_code == 200

    api_mon = client.get("/api/v1/admin/api-monitoring", headers=admin_headers)
    assert api_mon.status_code == 200
    assert api_mon.json()["summary"]["avg_latency_ms"] >= 0


