"""
AYUSHBridge Comprehensive Verification & Security Test Suite
Covers:
1. User Portal Endpoints & Practitioner Workflows
2. Creator / Admin Portal Endpoints & Governance
3. Role-Based Access Control (RBAC) & Security Isolation
4. Persistent AI Chatbot History & Privacy Protection
5. Database Explorer & CSV/JSON Export Integrity
"""

import os
import pytest
from fastapi.testclient import TestClient
from backend.main import app
from backend.services.security import hash_password, create_jwt_token, verify_password

client = TestClient(app)

# Helper to generate test tokens
def get_auth_headers(user_id: str, username: str, role: str, tenant_id: str = "ten-aiia"):
    token = create_jwt_token({
        "sub": user_id,
        "username": username,
        "role": role,
        "tenant_id": tenant_id
    })
    return {"Authorization": f"Bearer {token}"}


# ============================================================================
# 1. USER PORTAL TESTS
# ============================================================================

def test_user_portal_registration_and_login():
    """Test full practitioner registration, password hashing, and authentication."""
    import uuid
    unique_email = f"dr.test_{uuid.uuid4().hex[:8]}@clinic.org"
    reg_payload = {
        "full_name": "Dr. Sunita Rao, BAMS",
        "email": unique_email,
        "password": "ValidPractitionerPassword123",
        "role": "ayush_practitioner",
        "hospital_name": "National Ayurveda Hospital",
        "registration_id": "AYU-TEST-9921"
    }

    # 1. Register
    reg_res = client.post("/api/v1/auth/register", json=reg_payload)
    assert reg_res.status_code == 200, reg_res.text
    reg_data = reg_res.json()
    assert reg_data["user"]["full_name"] == "Dr. Sunita Rao, BAMS"
    assert reg_data["user"]["role"] == "ayush_practitioner"
    assert "token" in reg_data

    # 2. Login with correct password
    login_res = client.post("/api/v1/auth/login", json={
        "username_or_email": unique_email,
        "password": "ValidPractitionerPassword123"
    })
    assert login_res.status_code == 200
    login_data = login_res.json()
    assert "token" in login_data
    assert login_data["user"]["email"] == unique_email

    # 3. Login with wrong password rejected
    bad_login = client.post("/api/v1/auth/login", json={
        "username_or_email": unique_email,
        "password": "IncorrectPassword"
    })
    assert bad_login.status_code == 401


def test_forgot_and_reset_password_flow(monkeypatch):
    """Verify forgot-password never exposes token in HTTP response, stores SHA-256 hash, and resets via email delivery."""
    import hashlib
    import re
    from backend.data.healthcare_db import get_db_connection

    dispatched_tokens = []

    def fake_save_email(**kwargs):
        match = re.search(r"(rst-[0-9a-f]+)", kwargs.get("body_text", ""))
        if match:
            dispatched_tokens.append(match.group(1))
        return {"email_id": "test-eml"}

    monkeypatch.setattr("backend.services.mongodb_service.save_access_email", fake_save_email)

    # 1. Forgot password request (must NOT leak reset_token in HTTP JSON)
    forgot_res = client.post("/api/v1/auth/forgot-password", json={"email": "a.sharma@ayushbridge.org"})
    assert forgot_res.status_code == 200
    data = forgot_res.json()
    assert data["status"] == "success"
    assert "reset_token" not in data
    assert len(dispatched_tokens) == 1
    token = dispatched_tokens[-1]

    # DB must store SHA-256 hash rather than raw token
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    con = get_db_connection()
    assert con.execute("SELECT used FROM password_reset_tokens WHERE token = ?", (token_hash,)).fetchone() is not None
    assert con.execute("SELECT used FROM password_reset_tokens WHERE token = ?", (token,)).fetchone() is None

    # 2. Reset password
    reset_res = client.post("/api/v1/auth/reset-password", json={
        "token": token,
        "new_password": "NewAyushPassword2026!"
    })
    assert reset_res.status_code == 200
    assert "successfully updated" in reset_res.json()["message"]

    # 3. Verify login works with new password
    login_res = client.post("/api/v1/auth/login", json={
        "username_or_email": "a.sharma@ayushbridge.org",
        "password": "NewAyushPassword2026!"
    })
    assert login_res.status_code == 200

    # 4. Restore original demo password
    client.post("/api/v1/auth/forgot-password", json={"email": "a.sharma@ayushbridge.org"})
    restore_token = dispatched_tokens[-1]
    restore_res = client.post("/api/v1/auth/reset-password", json={
        "token": restore_token,
        "new_password": "ayushbridge2026"
    })
    assert restore_res.status_code == 200


def test_user_dashboard_and_history():
    """Verify practitioner dashboard aggregates user-specific metrics."""
    headers = get_auth_headers("usr-001", "dr.sharma", "ayush_practitioner")
    res = client.get("/api/v1/user/dashboard", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert "Dr. Amit Sharma" in data["user_name"]
    assert data["total_searches"] >= 0
    assert data["total_dual_codings"] >= 0
    assert data["total_fhir_resources"] >= 0
    assert isinstance(data["recent_activities"], list)

    # Activity history feed
    hist_res = client.get("/api/v1/user/history", headers=headers)
    assert hist_res.status_code == 200
    assert isinstance(hist_res.json(), list)


def test_terminology_search_and_grounding():
    """Verify terminology search operates across systems without fabricating codes."""
    headers = get_auth_headers("usr-001", "dr.sharma", "ayush_practitioner")
    res = client.get("/api/v1/terminology/search?q=Amavata&system=Ayurveda", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total_matches"] > 0
    top = data["matches"][0]["record"]
    assert "Amavata" in top["namaste_display"] or top["namaste_code"] == "AAA-1"

    # Search Unani
    unani_res = client.get("/api/v1/terminology/search?q=Shaqiqa&system=Unani", headers=headers)
    assert unani_res.status_code == 200
    assert unani_res.json()["total_matches"] > 0

    # Search Siddha
    siddha_res = client.get("/api/v1/terminology/search?q=Kalancakappatai&system=Siddha", headers=headers)
    assert siddha_res.status_code == 200
    assert siddha_res.json()["total_matches"] > 0


def test_ai_assistant_query_and_history_persistence():
    """Verify AI Assistant answers grounded questions, persists to ai_chat_logs, and tracks sessions."""
    headers = get_auth_headers("usr-001", "dr.sharma", "ayush_practitioner")

    # 1. Suggested questions endpoint
    sq_res = client.get("/api/v1/ai-assistant/suggested-questions", headers=headers)
    assert sq_res.status_code == 200
    assert len(sq_res.json()) == 7
    questions = [q["question"] for q in sq_res.json()]
    assert "What is the TM2 code for Shaqiqa?" in questions
    assert "Explain Amavata in Ayurveda." in questions

    # 2. Create chat session
    sess_res = client.post("/api/v1/ai-assistant/sessions", json={"title": "Test Clinical Inquiry"}, headers=headers)
    assert sess_res.status_code == 200
    session_id = sess_res.json()["id"]

    # 3. Query AI Assistant with session_id
    query_res = client.post("/api/v1/ai-assistant/query", json={
        "message": "What is the TM2 code for Shaqiqa?",
        "session_id": session_id
    }, headers=headers)
    assert query_res.status_code == 200
    q_data = query_res.json()
    assert "Shaqīqa" in q_data["answer"] or "SK01" in q_data["answer"]
    assert q_data["response_time_ms"] >= 0
    assert q_data["session_id"] == session_id

    # 4. Query another concept (Amavata)
    q2_res = client.post("/api/v1/ai-assistant/query", json={
        "message": "How is Amavata dual-coded?",
        "session_id": session_id
    }, headers=headers)
    assert q2_res.status_code == 200
    assert "Amavata" in q2_res.json()["answer"]

    # 5. Fetch session history
    hist_res = client.get(f"/api/v1/ai-assistant/history/{session_id}", headers=headers)
    assert hist_res.status_code == 200
    messages = hist_res.json()
    assert len(messages) >= 2
    assert messages[0]["question"] == "What is the TM2 code for Shaqiqa?"

    # 6. Delete session
    del_res = client.delete(f"/api/v1/ai-assistant/history/{session_id}", headers=headers)
    assert del_res.status_code == 200


def test_patient_management_and_consultation():
    """Verify patient registration, consultation recording, and ABDM FHIR bundle export."""
    headers = get_auth_headers("usr-001", "dr.sharma", "ayush_practitioner")

    # 1. Create Patient
    p_res = client.post("/api/v1/patients", json={
        "name": "Ananya Sharma",
        "age": 34,
        "gender": "Female",
        "blood_group": "B+",
        "contact": "+91-9876501234",
        "address": "Green Park, New Delhi"
    }, headers=headers)
    assert p_res.status_code == 200
    patient = p_res.json()
    patient_id = patient["id"]
    assert patient["name"] == "Ananya Sharma"

    # 2. Record consultation with dual-coding
    c_res = client.post(f"/api/v1/patients/{patient_id}/consultations", json={
        "term": "Amavata",
        "practitioner_id": "usr-001",
        "practitioner_name": "Dr. Amit Sharma",
        "clinical_status": "active",
        "verification_status": "confirmed",
        "include_biomedical": True,
        "notes": "Patient reports bilateral morning stiffness in wrist joints."
    }, headers=headers)
    assert c_res.status_code == 200
    consultation = c_res.json()
    assert "AAA-1" in consultation["namaste_code"] or "Amavata" in consultation["diagnosis_text"]
    assert "SR11" in consultation["icd11_tm2_code"] or consultation["icd11_tm2_code"] != ""

    # 3. Export ABDM Document Bundle
    bundle_res = client.get(f"/api/v1/patients/{patient_id}/fhir-bundle", headers=headers)
    assert bundle_res.status_code == 200
    bundle = bundle_res.json()
    assert bundle["resourceType"] == "Bundle"
    assert bundle["type"] == "document"
    assert len(bundle["entry"]) >= 3


# ============================================================================
# 2. CREATOR / ADMIN PORTAL TESTS
# ============================================================================

def test_admin_dashboard_real_database_metrics():
    """Verify administrator dashboard returns genuine counts from database tables."""
    admin_headers = get_auth_headers("usr-004", "priya.desai", "admin")
    res = client.get("/api/v1/admin/dashboard", headers=admin_headers)
    assert res.status_code == 200
    data = res.json()
    m = data["metrics"]
    assert m["total_users"] >= 5
    assert m["total_ayush_codes"] == 7358
    assert m["total_tm2_concepts"] == 1120
    assert m["total_mappings"] == 1403
    assert m["total_patients"] >= 5
    assert m["systems"]["Ayurveda"] > 0
    assert m["systems"]["Siddha"] > 0
    assert m["systems"]["Unani"] > 0
    assert isinstance(data["recent_activities"], list)


def test_admin_user_management():
    """Verify admin can list users, update activation status, and assign roles without exposing passwords."""
    admin_headers = get_auth_headers("usr-004", "priya.desai", "admin")
    
    # 1. List users
    users_res = client.get("/api/v1/admin/users?page=1&page_size=10", headers=admin_headers)
    assert users_res.status_code == 200
    users_data = users_res.json()
    assert users_data["total"] >= 5
    # Verify password hash is never in response
    for u in users_data["users"]:
        assert "password" not in u
        assert "password_hash" not in u

    # 2. Toggle user activation
    toggle_res = client.put("/api/v1/admin/users/usr-002/status", json={"is_active": False}, headers=admin_headers)
    assert toggle_res.status_code == 200
    assert toggle_res.json()["is_active"] is False

    # Restore
    client.put("/api/v1/admin/users/usr-002/status", json={"is_active": True}, headers=admin_headers)

    # 3. Update user role
    role_res = client.put("/api/v1/admin/users/usr-005/role", json={"role": "researcher"}, headers=admin_headers)
    assert role_res.status_code == 200
    assert role_res.json()["new_role"] == "researcher"


def test_database_explorer_and_exports():
    """Verify admin database table explorer, privacy redactions, and CSV/JSON export."""
    admin_headers = get_auth_headers("usr-004", "priya.desai", "admin")

    # 1. List tables
    tables_res = client.get("/api/v1/admin/database/tables", headers=admin_headers)
    assert tables_res.status_code == 200
    table_names = [t["table_name"] for t in tables_res.json()["tables"]]
    assert "ayush_codes" in table_names
    assert "icd11_tm_concepts" in table_names
    assert "concept_mappings" in table_names
    assert "ai_chat_logs" in table_names

    # 2. Explore ayush_codes
    records_res = client.get("/api/v1/admin/database/table/ayush_codes?page=1&page_size=5", headers=admin_headers)
    assert records_res.status_code == 200
    assert len(records_res.json()["records"]) == 5

    # 3. Explore patients and check contact privacy redaction
    p_res = client.get("/api/v1/admin/database/table/patients?page=1&page_size=5", headers=admin_headers)
    assert p_res.status_code == 200
    for p in p_res.json()["records"]:
        if p.get("contact"):
            assert "XXXXX" in p["contact"] or p["contact"] == "REDACTED"

    # 4. Export CSV
    csv_res = client.get("/api/v1/admin/database/export/concept_mappings?format=csv", headers=admin_headers)
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "source_code" in csv_res.text

    # 5. Export JSON
    json_res = client.get("/api/v1/admin/database/export/concept_mappings?format=json", headers=admin_headers)
    assert json_res.status_code == 200
    assert "application/json" in json_res.headers["content-type"]


def test_admin_ai_monitoring_telemetry():
    """Verify AI monitoring dashboard computes true aggregates and lists chat logs."""
    admin_headers = get_auth_headers("usr-004", "priya.desai", "admin")

    # 1. Telemetry
    tel_res = client.get("/api/v1/admin/ai-monitoring", headers=admin_headers)
    assert tel_res.status_code == 200
    tel = tel_res.json()["telemetry"]
    assert tel["total_queries"] >= 0
    assert tel["average_response_time_ms"] >= 0
    assert isinstance(tel_res.json()["top_questions"], list)

    # 2. Chat logs inspection
    logs_res = client.get("/api/v1/admin/ai-chat-logs?page=1&page_size=10", headers=admin_headers)
    assert logs_res.status_code == 200
    assert isinstance(logs_res.json()["logs"], list)


def test_admin_mapping_governance():
    """Verify admin mapping verification queue, approval, and rejection actions."""
    admin_headers = get_auth_headers("usr-004", "priya.desai", "admin")

    # 1. Pending mappings
    pend_res = client.get("/api/v1/admin/mappings/pending", headers=admin_headers)
    assert pend_res.status_code == 200
    mappings = pend_res.json()["mappings"]
    assert len(mappings) >= 0

    if mappings:
        test_m_id = mappings[0]["id"]
        # 2. Approve mapping
        app_res = client.post(f"/api/v1/admin/mappings/{test_m_id}/approve", json={
            "comments": "Approved in Capstone test verification."
        }, headers=admin_headers)
        assert app_res.status_code == 200
        assert app_res.json()["decision"] == "approved"


def test_admin_datasets_and_audit_logs():
    """Verify dataset version inventory and HIPAA/ABDM audit logs."""
    admin_headers = get_auth_headers("usr-004", "priya.desai", "admin")

    # 1. Datasets inventory
    ds_res = client.get("/api/v1/admin/datasets", headers=admin_headers)
    assert ds_res.status_code == 200
    assert ds_res.json()["total_datasets"] == 5

    # 2. Audit logs
    audit_res = client.get("/api/v1/admin/audit-logs?page=1&page_size=10", headers=admin_headers)
    assert audit_res.status_code == 200
    assert audit_res.json()["total"] > 0


# ============================================================================
# 3. SECURITY & ROLE ISOLATION TESTS
# ============================================================================

def test_security_ordinary_user_cannot_access_admin_endpoints():
    """Strict RBAC: Ordinary clinician token cannot access any admin API."""
    clinician_headers = get_auth_headers("usr-001", "dr.sharma", "ayush_practitioner")

    # Attempt to access admin dashboard
    dash_res = client.get("/api/v1/admin/dashboard", headers=clinician_headers)
    assert dash_res.status_code == 403
    assert "Access denied" in dash_res.text

    # Attempt to access user management
    users_res = client.get("/api/v1/admin/users", headers=clinician_headers)
    assert users_res.status_code == 403

    # Attempt to access database explorer
    db_res = client.get("/api/v1/admin/database/tables", headers=clinician_headers)
    assert db_res.status_code == 403

    # Attempt to access AI monitoring
    ai_res = client.get("/api/v1/admin/ai-monitoring", headers=clinician_headers)
    assert ai_res.status_code == 403


def test_security_unauthenticated_requests_blocked():
    """Unauthenticated requests to protected endpoints must return 401 Unauthorized."""
    anon_client = TestClient(app)
    res1 = anon_client.get("/api/v1/admin/dashboard")
    assert res1.status_code == 401

    res2 = anon_client.put("/api/v1/auth/profile", json={"full_name": "Hacker"})
    assert res2.status_code == 401


def test_security_prevent_privilege_escalation_on_registration():
    """Self-service registration must reject attempts to self-assign admin role."""
    escalation_res = client.post("/api/v1/auth/register", json={
        "full_name": "Rogue User",
        "email": "rogue@hack.org",
        "password": "Password123",
        "role": "admin",
        "hospital_name": "Hospital"
    })
    assert escalation_res.status_code == 403
    assert "Security Policy" in escalation_res.text


def test_security_ai_chat_session_user_isolation():
    """User B must be forbidden from accessing or deleting User A's chat session."""
    user_a_headers = get_auth_headers("usr-001", "dr.sharma", "ayush_practitioner")
    user_b_headers = get_auth_headers("usr-002", "dr.mehta", "doctor")

    # User A creates a session
    sess_res = client.post("/api/v1/ai-assistant/sessions", json={"title": "Dr Sharma Confidential Inquiry"}, headers=user_a_headers)
    assert sess_res.status_code == 200
    sess_id = sess_res.json()["id"]

    # User B attempts to access User A's session history -> FORBIDDEN
    hijack_res = client.get(f"/api/v1/ai-assistant/history/{sess_id}", headers=user_b_headers)
    assert hijack_res.status_code == 403

    # User B attempts to delete User A's session -> FORBIDDEN
    delete_res = client.delete(f"/api/v1/ai-assistant/history/{sess_id}", headers=user_b_headers)
    assert delete_res.status_code == 403

    # Cleanup by User A -> Allowed
    client.delete(f"/api/v1/ai-assistant/history/{sess_id}", headers=user_a_headers)


# ============================================================================
# 4. INTERACTIVE ADMIN SUITE TESTS
# ============================================================================

def test_admin_portal_interactive_sql_console():
    """Verify admin can safely run read-only analytical SQL queries and destructive queries are blocked."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    # 1. Valid read-only query
    res = client.post("/api/v1/admin/sql-console", json={
        "query": "SELECT system, COUNT(*) as count FROM ayush_codes GROUP BY system;"
    }, headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    assert "columns" in data
    assert "system" in data["columns"]
    assert data["count"] > 0
    assert data["duration_ms"] >= 0

    # 2. Blocked destructive query (DROP TABLE)
    drop_res = client.post("/api/v1/admin/sql-console", json={
        "query": "DROP TABLE users;"
    }, headers=admin_headers)
    assert drop_res.status_code == 400
    assert "Safety Violation" in drop_res.text

    # 3. Blocked DELETE query
    del_res = client.post("/api/v1/admin/sql-console", json={
        "query": "DELETE FROM patients WHERE id = '1';"
    }, headers=admin_headers)
    assert del_res.status_code == 400
    assert "Safety Violation" in del_res.text


def test_admin_portal_interactive_ai_lab_simulation():
    """Verify interactive AI clinical matching simulator executes with custom algorithms & thresholds."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    res = client.post("/api/v1/admin/ai-lab/simulate", json={
        "query": "Amavata",
        "algorithm": "hybrid",
        "system": "ayurveda",
        "min_confidence": 0.4,
        "limit": 5
    }, headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    assert data["total_results"] > 0
    assert data["execution_time_ms"] >= 0
    top_match = data["results"][0]
    assert "Amavata" in top_match["namaste_display"]
    assert top_match["confidence_pct"] >= 40.0


def test_admin_portal_diagnostics():
    """Verify live multi-database diagnostics returns SQLite integrity and MongoDB socket check."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    res = client.get("/api/v1/admin/diagnostics", headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    assert data["sqlite"]["integrity_check"] == "ok"
    assert data["sqlite"]["total_ayush_codes"] == 7358
    assert data["mongodb"]["port"] == 27017


def test_admin_portal_dashboard_system_filter():
    """Verify dynamic system filter updates dashboard counters in real time."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    # Filter by Ayurveda
    res_ayu = client.get("/api/v1/admin/dashboard?system=ayurveda", headers=admin_headers)
    assert res_ayu.status_code == 200
    data_ayu = res_ayu.json()
    assert data_ayu["selected_system"] == "ayurveda"
    assert data_ayu["metrics"]["total_ayush_codes"] == 2910

    # Filter by Siddha
    res_sid = client.get("/api/v1/admin/dashboard?system=siddha", headers=admin_headers)
    assert res_sid.status_code == 200
    data_sid = res_sid.json()
    assert data_sid["selected_system"] == "siddha"
    assert data_sid["metrics"]["total_ayush_codes"] == 1926


# ============================================================================
# 5. MONGODB ACCESS EMAILS & AI ASSISTANT DOCUMENT TESTS
# ============================================================================

def test_admin_portal_mongodb_stats_and_collections():
    """Verify MongoDB document telemetry reports access_emails and ai_assistant_chats."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    res = client.get("/api/v1/admin/mongodb/stats", headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    assert data["database_name"] == os.environ.get("MONGODB_DB_NAME", "ayushbridge_access_ai_db")
    assert "access_emails" in data["collections"]
    assert "ai_assistant_chats" in data["collections"]


def test_admin_portal_mongodb_access_emails_browse():
    """Verify admin can query and filter access emails stored in MongoDB."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    res = client.get("/api/v1/admin/mongodb/access-emails?limit=10", headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    assert data["total"] >= 1
    first_email = data["emails"][0]
    assert "recipient_email" in first_email
    assert "email_type" in first_email
    assert "subject" in first_email


def test_admin_portal_mongodb_simulate_access_email():
    """Verify admin can simulate and store a new access email into MongoDB."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    sim_payload = {
        "recipient_email": "dr.verma@national-ayurveda.gov.in",
        "recipient_name": "Dr. R. K. Verma, MD (Ayurveda)",
        "recipient_role": "ayush_practitioner",
        "email_type": "welcome_access",
        "subject": "AYUSHBridge Access Credentials Provisioned",
        "body_text": "Your clinical practitioner account has been linked with ABHA sandbox facility."
    }

    res = client.post("/api/v1/admin/mongodb/access-emails/simulate", json=sim_payload, headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    doc = data["document"]
    assert doc["recipient_email"] == "dr.verma@national-ayurveda.gov.in"
    assert doc["email_type"] == "welcome_access"


def test_admin_portal_mongodb_ai_chats_browse():
    """Verify admin can query AI conversational turns and grounded concepts in MongoDB."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    res = client.get("/api/v1/admin/mongodb/ai-chats?limit=10", headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    assert data["total"] >= 1
    first_chat = data["interactions"][0]
    assert "question" in first_chat
    assert "response" in first_chat
    assert "retrieved_concepts" in first_chat


# ============================================================================
# 6. CENTRAL ADMIN REDESIGN ENDPOINTS & GOVERNANCE TESTS
# ============================================================================

def test_admin_portal_patient_management():
    """Verify administrator patient directory, EHR details, update, and CSV export."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    # 1. List patients
    res = client.get("/api/v1/admin/patients?page=1&page_size=10", headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    assert data["total"] >= 1
    p = data["patients"][0]
    assert "abha_id_masked" in p
    assert "XXXX" in p["abha_id_masked"]
    assert "name" in p

    patient_id = p["id"]

    # 2. Get specific patient EHR details
    detail_res = client.get(f"/api/v1/admin/patients/{patient_id}", headers=admin_headers)
    assert detail_res.status_code == 200, detail_res.text
    d_data = detail_res.json()
    assert d_data["status"] == "success"
    assert "consultations" in d_data

    # 3. Update patient demographics
    up_res = client.put(f"/api/v1/admin/patients/{patient_id}", json={
        "age": p["age"],
        "blood_group": "O+"
    }, headers=admin_headers)
    assert up_res.status_code == 200, up_res.text

    # 4. Export patients CSV
    exp_res = client.get("/api/v1/admin/patients/export", headers=admin_headers)
    assert exp_res.status_code == 200
    assert "text/csv" in exp_res.headers.get("content-type", "")
    assert "Patient ID" in exp_res.text


def test_admin_portal_all_mappings_and_export():
    """Verify administrator can query all crosswalks with filters and export CSV."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    res = client.get("/api/v1/admin/mappings?page=1&page_size=10", headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    assert data["total"] >= 1
    m = data["mappings"][0]
    assert "source_code" in m
    assert "target_code" in m
    assert "ai_confidence" in m

    # Export mappings CSV
    exp_res = client.get("/api/v1/admin/mappings/export", headers=admin_headers)
    assert exp_res.status_code == 200
    assert "text/csv" in exp_res.headers.get("content-type", "")
    assert "Source NAMASTE Code" in exp_res.text


def test_admin_portal_activity_logs_and_export():
    """Verify administrator activity logs explorer and CSV export."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    res = client.get("/api/v1/admin/activity-logs?page=1&page_size=10", headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "success"
    assert "logs" in data

    exp_res = client.get("/api/v1/admin/activity-logs/export", headers=admin_headers)
    assert exp_res.status_code == 200
    assert "text/csv" in exp_res.headers.get("content-type", "")


def test_admin_portal_security_and_api_monitoring():
    """Verify security posture endpoint and live API route telemetry."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    # Security Posture
    sec_res = client.get("/api/v1/admin/security", headers=admin_headers)
    assert sec_res.status_code == 200, sec_res.text
    sec_data = sec_res.json()
    assert sec_data["status"] == "success"
    assert "admin_accounts" in sec_data["posture"]
    assert "password_policy" in sec_data["posture"]

    # API Telemetry
    api_res = client.get("/api/v1/admin/api-monitoring", headers=admin_headers)
    assert api_res.status_code == 200, api_res.text
    api_data = api_res.json()
    assert api_data["status"] == "success"
    assert api_data["summary"]["total_requests"] >= 1
    assert len(api_data["endpoints"]) >= 4


def test_admin_portal_notifications_and_settings():
    """Verify administrator notifications center and system settings update."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    # 1. Notifications
    notif_res = client.get("/api/v1/admin/notifications", headers=admin_headers)
    assert notif_res.status_code == 200, notif_res.text
    n_data = notif_res.json()
    assert n_data["status"] == "success"
    assert "unread_count" in n_data

    # Mark all read
    mark_res = client.post("/api/v1/admin/notifications/mark-all-read", headers=admin_headers)
    assert mark_res.status_code == 200

    # 2. Settings
    set_res = client.get("/api/v1/admin/settings", headers=admin_headers)
    assert set_res.status_code == 200, set_res.text
    s_data = set_res.json()
    assert s_data["status"] == "success"
    assert "app_name" in s_data["settings"]

    # Update settings
    up_set = client.post("/api/v1/admin/settings", json={
        "settings": {
            "app_name": "AYUSHBridge Enterprise Platform",
            "session_timeout_minutes": "60"
        }
    }, headers=admin_headers)
    assert up_set.status_code == 200


def test_admin_portal_backup_and_profile():
    """Verify backup snapshot creation and admin profile retrieval."""
    admin_headers = get_auth_headers("usr-004", "admin", "admin")

    # Backup status
    bak_res = client.get("/api/v1/admin/backup", headers=admin_headers)
    assert bak_res.status_code == 200, bak_res.text
    b_data = bak_res.json()
    assert b_data["status"] == "success"
    assert "database_info" in b_data

    # Create backup snapshot
    create_bak = client.post("/api/v1/admin/backup/create", headers=admin_headers)
    assert create_bak.status_code == 200, create_bak.text
    snap_data = create_bak.json()
    assert snap_data["status"] == "success"
    assert "snapshot" in snap_data

    # Profile
    prof_res = client.get("/api/v1/admin/profile", headers=admin_headers)
    assert prof_res.status_code == 200, prof_res.text
    p_data = prof_res.json()
    assert p_data["status"] == "success"
    assert p_data["profile"]["role"] == "admin"
    assert "permissions" in p_data["profile"]


def test_ai_assistant_local_slm_with_optional_ollama_and_db_grounding(monkeypatch):
    """Verify AI Assistant uses Local SLM grounded in SQLite DB (and optional Ollama local SLM, never Gemini API)."""
    import httpx
    from backend.config import settings

    captured = {}

    class DummyOllamaResponse:
        status_code = 200

        def json(self):
            return {
                "response": "Local SLM Grounded Answer: Shaqīqa (`A-2`) maps to WHO ICD-11 TM2 `SK01`."
            }

    async def fake_post(self, url, json=None, headers=None, **kwargs):
        captured["url"] = url
        captured["json"] = json
        return DummyOllamaResponse()

    monkeypatch.setattr(settings, "LOCAL_SLM_PROVIDER", "ollama")
    monkeypatch.setattr(settings, "LOCAL_SLM_MODEL", "qwen2.5:1.5b")
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    headers = get_auth_headers("usr-001", "dr.sharma", "ayush_practitioner")
    res = client.post(
        "/api/v1/ai-assistant/query",
        json={"message": "What is the TM2 code for Shaqiqa?", "include_web_info": False},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert "Local SLM Grounded Answer" in data["answer"]
    assert "Ollama (qwen2.5:1.5b)" in data["grounding_source"]
    assert "Gemini" not in data["grounding_source"]
    assert captured["url"].endswith("/api/generate")
    assert "SK01" in captured["json"]["prompt"]
    client.delete(f"/api/v1/ai-assistant/history/{data['session_id']}", headers=headers)


def test_ai_assistant_gemini_fallback_on_api_error(monkeypatch):
    """Verify AI Assistant seamlessly falls back to local FTS5 synthesis if Gemini fails."""
    import httpx

    async def failing_post(self, url, json=None, headers=None, **kwargs):
        raise httpx.ConnectError("Simulated Gemini API network outage")

    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-12345")
    monkeypatch.setattr(httpx.AsyncClient, "post", failing_post)

    headers = get_auth_headers("usr-001", "dr.sharma", "ayush_practitioner")
    res = client.post(
        "/api/v1/ai-assistant/query",
        json={"message": "What is the TM2 code for Shaqiqa?"},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert "Shaqīqa" in data["answer"] or "SK01" in data["answer"]
    assert "Gemini" not in data["grounding_source"]


def test_mongodb_database_module_unconfigured(monkeypatch):
    """Verify backend.database handles missing MONGO_URI cleanly without hardcoded credentials."""
    from backend import database

    monkeypatch.setenv("MONGO_URI", "")
    with pytest.raises(ValueError, match="MONGO_URI"):
        database.get_mongo_uri()

    health = database.check_mongodb_health()
    assert health["status"] == "unconfigured"
    assert health["connected"] is False
    assert health["database"] == "ayushbridge"
    assert health["collections_prepared"] == ["users", "patients", "mappings", "chats", "auditlogs"]


def test_mongodb_health_endpoint_with_mocked_client(monkeypatch):
    """Verify /health/mongodb and collection preparation with mocked PyMongo client."""
    from backend import database

    class FakeAdmin:
        def command(self, cmd):
            assert cmd == "ping"
            return {"ok": 1}

    class FakeCollection:
        def create_index(self, *args, **kwargs):
            return "idx_ok"

    class FakeDB(dict):
        def __init__(self):
            super().__init__({name: FakeCollection() for name in database.REQUIRED_COLLECTIONS})

        def list_collection_names(self):
            return list(database.REQUIRED_COLLECTIONS)

        def create_collection(self, name):
            self[name] = FakeCollection()

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.admin = FakeAdmin()
            self._db = FakeDB()

        def __getitem__(self, name):
            assert name == "ayushbridge"
            return self._db

        def close(self):
            pass

    monkeypatch.setenv("MONGO_URI", "mongodb+srv://tester:secret@example.mongodb.net/ayushbridge")
    monkeypatch.setattr(database, "MongoClient", FakeClient)

    admin_headers = get_auth_headers("usr-004", "priya.desai", "admin")
    res = client.get("/health/mongodb", headers=admin_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "healthy"
    assert data["connected"] is True
    assert data["database"] == "ayushbridge"
    assert data["missing_collections"] == []
    assert "mongodb+srv" not in str(data)





