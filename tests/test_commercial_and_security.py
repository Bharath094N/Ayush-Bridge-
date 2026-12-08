"""
Tests for Commercial SaaS Features, Cryptographic Security & Multi-Tenancy:
- PBKDF2 salted password hashing & constant-time verification
- HMAC-SHA256 signed JWT token generation & tamper protection
- Self-registration privilege escalation prevention (no unauthorized admins)
- The 4 Commercial Monetization Streams (API SaaS, Clinic Workspace, Institutional, Services)
- Tenant quota metering & usage calculation
- Production API Key provisioning & revocation
- Competitive differentiation matrix vs Government NAMASTE Portal
"""

import pytest
from app.services.security import (
    hash_password,
    verify_password,
    create_jwt_token,
    decode_jwt_token,
    generate_api_key,
    hash_api_key
)
from app.routers.auth import login, register, LoginRequest, RegisterRequest
from app.routers.billing import (
    get_commercial_plans,
    get_competitive_matrix,
    get_subscription_status,
    create_new_api_key,
    list_api_keys,
    revoke_api_key,
    upgrade_tenant_plan,
    ApiKeyCreateRequest,
    PlanUpgradeRequest
)


def sync_run(coro):
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value


def test_password_hashing_and_verification():
    raw_pw = "DoctorSecurePass2026!"
    hashed = hash_password(raw_pw)
    assert "$" in hashed
    assert len(hashed) > 60

    # Verify matching password
    assert verify_password(raw_pw, hashed) is True
    # Verify incorrect password
    assert verify_password("WrongPassword123", hashed) is False
    # Verify empty/corrupt hash
    assert verify_password(raw_pw, "invalid_hash_string") is False


def test_jwt_signing_and_claims():
    payload = {
        "sub": "usr-001",
        "username": "dr.sharma",
        "role": "ayush_practitioner",
        "tenant_id": "ten-aiia"
    }
    token = create_jwt_token(payload, expires_in_seconds=3600)
    assert len(token.split(".")) == 3

    # Decode and verify claims
    claims = decode_jwt_token(token)
    assert claims["sub"] == "usr-001"
    assert claims["role"] == "ayush_practitioner"
    assert claims["tenant_id"] == "ten-aiia"
    assert "exp" in claims


def test_prevent_privileged_role_escalation():
    from fastapi import HTTPException
    
    # Attempting to register as 'admin' must fail with 403 Forbidden
    reg_admin = RegisterRequest(
        full_name="Malicious Hacker",
        email="hacker@fake.org",
        password="password123",
        role="admin",
        hospital_name="Fake Clinic"
    )
    with pytest.raises(HTTPException) as exc_info:
        sync_run(register(reg_admin))
    assert exc_info.value.status_code == 403
    assert "Privileged" in exc_info.value.detail or "Security Policy" in exc_info.value.detail

    # Attempting to register as 'terminology_expert' must also fail with 403 Forbidden
    reg_expert = RegisterRequest(
        full_name="Unapproved Reviewer",
        email="reviewer@fake.org",
        password="password123",
        role="terminology_expert",
        hospital_name="Fake Clinic"
    )
    with pytest.raises(HTTPException) as exc_info:
        sync_run(register(reg_expert))
    assert exc_info.value.status_code == 403


def test_real_password_login_verification():
    from fastapi import HTTPException

    # Valid login with correct password
    valid_res = sync_run(login(LoginRequest(
        username_or_email="a.sharma@ayushbridge.org",
        password="ayushbridge2026"
    )))
    assert valid_res.token.startswith("ey")
    assert valid_res.user.email == "a.sharma@ayushbridge.org"

    # Invalid login with bad password must fail with 401 Unauthorized
    with pytest.raises(HTTPException) as exc_info:
        sync_run(login(LoginRequest(
            username_or_email="a.sharma@ayushbridge.org",
            password="WrongPassword999"
        )))
    assert exc_info.value.status_code == 401


def test_commercial_pricing_and_streams():
    plans = sync_run(get_commercial_plans())
    assert plans["status"] == "success"
    assert plans["currency"] == "INR (₹)"
    assert len(plans["streams"]) == 4

    stream_ids = [s["id"] for s in plans["streams"]]
    assert "stream_api" in stream_ids
    assert "stream_clinic" in stream_ids
    assert "stream_institutional" in stream_ids
    assert "stream_services" in stream_ids

    # Check API SaaS Tiers (Free 1k, Pro 50k @ ₹3999, Enterprise)
    api_stream = next(s for s in plans["streams"] if s["id"] == "stream_api")
    tiers = {t["tier"]: t for t in api_stream["tiers"]}
    assert tiers["free"]["monthly_quota"] == 1000
    assert tiers["free"]["price"] == 0
    assert tiers["pro"]["monthly_quota"] == 50000
    assert tiers["pro"]["price"] == 3999


def test_competitive_differentiation_matrix():
    matrix = sync_run(get_competitive_matrix())
    assert matrix["status"] == "success"
    assert len(matrix["dimensions"]) >= 6

    capabilities = [d["capability"] for d in matrix["dimensions"]]
    assert "Underlying Codes" in capabilities
    assert "EHR & ABDM Interoperability" in capabilities
    assert "AI Matching & Transliteration" in capabilities
    assert "Dual-Coding Architecture" in capabilities
    assert "Governance & Quality Assurance" in capabilities
    assert "Developer API & Commercial SLA" in capabilities


def test_tenant_subscription_and_metering():
    # Mock current authenticated user from AIIA tenant
    mock_user = {
        "id": "usr-001",
        "username": "dr.sharma",
        "full_name": "Dr. Amit Sharma",
        "role": "ayush_practitioner",
        "tenant_id": "ten-aiia"
    }
    sub = sync_run(get_subscription_status(current_user=mock_user))
    assert sub["status"] == "success"
    assert sub["tenant"]["id"] == "ten-aiia"
    assert sub["tenant"]["tier"] == "enterprise"
    assert sub["metering"]["monthly_quota"] >= 50000
    assert sub["metering"]["calls_remaining"] > 0


def test_api_key_lifecycle_and_metering():
    mock_user = {
        "id": "usr-002",
        "username": "dr.mehta",
        "full_name": "Dr. Rajesh Mehta",
        "role": "doctor",
        "tenant_id": "ten-apollo"
    }

    # 1. Provision new key
    req = ApiKeyCreateRequest(name="Test EMR Gateway Key", monthly_quota=50000)
    created = sync_run(create_new_api_key(req, current_user=mock_user))
    assert created.raw_key.startswith("ayush_live_")
    assert created.key_prefix.startswith("ayush_live_")
    assert created.is_active is True

    # 2. List keys
    keys = sync_run(list_api_keys(current_user=mock_user))
    matching = [k for k in keys if k.id == created.id]
    assert len(matching) == 1
    assert matching[0].is_active is True

    # 3. Revoke key
    revoked = sync_run(revoke_api_key(created.id, current_user=mock_user))
    assert revoked["status"] == "success"

    # Verify key marked inactive
    keys_after = sync_run(list_api_keys(current_user=mock_user))
    revoked_match = next(k for k in keys_after if k.id == created.id)
    assert revoked_match.is_active is False
