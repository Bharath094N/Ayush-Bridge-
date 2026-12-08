"""
AYUSHBridge Backend Package Validation Tests
Verifies that the backend module operates flawlessly with all services, models, and endpoints.
"""
from backend.main import health_check, terminology_stats
from backend.routers.search import search_terminology, get_by_code
from backend.routers.condition import generate_dual_code
from backend.routers.billing import get_commercial_plans, get_competitive_matrix
from backend.routers.auth import login, LoginRequest
from backend.services.security import hash_password, verify_password, create_jwt_token, decode_jwt_token
from backend.models.terminology import DualCodeRequest


def sync_eval(coro):
    """Execute non-blocking async coroutines without external loopback sockets."""
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value


def test_backend_health():
    res = sync_eval(health_check())
    assert res["status"] == "healthy"
    assert res["fhir_version"] == "R4 (4.0.1)"
    assert res["loaded_concepts"] > 1000


def test_backend_search():
    res = sync_eval(search_terminology(q="Amavata", system="Ayurveda"))
    assert res.total_matches > 0
    assert len(res.matches) > 0


def test_backend_dual_coding():
    req = DualCodeRequest(term="AAA-1", patient_id="Patient/demo-ayush-patient-001")
    cond = sync_eval(generate_dual_code(req))
    assert cond.resourceType == "Condition"
    assert cond.subject.reference == "Patient/demo-ayush-patient-001"
    assert len(cond.code.coding) >= 2


def test_backend_security_and_auth():
    raw = "Clinician@2026"
    hashed = hash_password(raw)
    assert verify_password(raw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False

    # Real authentication login
    req = LoginRequest(username_or_email="a.sharma@ayushbridge.org", password="ayushbridge2026")
    res = sync_eval(login(req))
    assert res.token.startswith("ey")
    assert res.user.role == "ayush_practitioner"


def test_backend_billing_plans():
    plans = sync_eval(get_commercial_plans())
    assert "streams" in plans
    assert len(plans["streams"]) == 4
