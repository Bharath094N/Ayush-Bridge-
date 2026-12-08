"""
Mandatory Sign-In Authentication & Website Access Protection Test Suite
Validates all Section 9 Testing Requirements:
1. Open website without login -> redirect to Login page
2. Open dashboard / user / chatbot / terminology / dual-coding / fhir-generator URLs without login -> redirect to Login
3. Open admin URL without login -> redirect to Login
4. Access protected APIs & AI chatbot without authentication -> HTTP 401
5. Incorrect password -> Login rejected (HTTP 401) + brute-force rate limit (HTTP 429)
6. Passwordless / role-only login disabled & demo-login disabled by default
7. Correct credentials -> Login succeeds with HttpOnly, SameSite=lax cookie + session
8. Normal user accesses admin page or admin API -> HTTP 403
9. Admin accesses admin page -> Allowed (HTTP 200)
10. Refresh after login preserves cookie session
11. Logout invalidates server-side session, clears cookie, blocks back/protected access
12. Expired session rejected (HTTP 401 API, 302 login redirect for pages)
"""

import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.config import settings
from backend.data.healthcare_db import DB_PATH
from backend.main import app
from backend.services.security import reset_all_login_rate_limits


def _new_client() -> TestClient:
    return TestClient(app)


def test_open_website_and_protected_urls_without_login_redirect():
    c = _new_client()
    for path in [
        "/",
        "/user",
        "/dashboard",
        "/chatbot",
        "/terminology",
        "/dual-coding",
        "/fhir-generator",
        "/patients",
        "/history",
        "/admin",
        "/user-assets/index.html",
        "/admin-assets/index.html",
    ]:
        res = c.get(path, follow_redirects=False)
        assert res.status_code == 302, f"Expected 302 redirect for {path}, got {res.status_code}"
        loc = res.headers["location"]
        assert loc.startswith("/login"), f"Expected redirect to /login for {path}, got {loc}"
        assert "no-store" in res.headers.get("cache-control", "").lower()

    # Login page itself is public and renders the AYUSHBridge Sign-In UI
    login_res = c.get("/login")
    assert login_res.status_code == 200
    assert "Sign In to AYUSHBridge" in login_res.text
    assert 'type="password"' in login_res.text
    assert "togglePasswordVisibility" in login_res.text


def test_protected_apis_require_authentication():
    c = _new_client()
    protected_gets = [
        "/api/v1/auth/me",
        "/api/v1/auth/users",
        "/api/v1/user/dashboard",
        "/api/v1/user/history",
        "/api/v1/terminology/search?q=Amavata",
        "/api/v1/terminology/AAA-1",
        "/ConceptMap/$translate?code=AAA-1",
        "/ConceptMap/namaste-to-icd11tm2",
        "/api/v1/patients",
        "/api/v1/verifications",
        "/api/v1/analytics/dashboard",
        "/api/v1/analytics/audit-logs",
        "/api/v1/analytics/export/csv",
        "/api/v1/ai-lab/benchmarks",
        "/api/v1/ai-assistant/suggested-questions",
        "/api/v1/ai-assistant/sessions",
        "/api/v1/ai-assistant/history",
        "/api/v1/billing/plans",
        "/api/v1/admin/dashboard",
        "/api/v1/stats",
        "/download/codebase.zip",
    ]
    for url in protected_gets:
        res = c.get(url)
        assert res.status_code == 401, f"Expected 401 for GET {url}, got {res.status_code}"

    for url, payload in [
        ("/api/v1/ai-assistant/query", {"message": "Explain Amavata"}),
        ("/api/v1/ai-assistant/stream", {"message": "Explain Amavata"}),
        ("/api/v1/condition/dual-code", {"term": "Amavata"}),
        ("/api/v1/patients", {"name": "Unauthorized Test", "age": 30, "gender": "Male"}),
    ]:
        res = c.post(url, json=payload)
        assert res.status_code == 401, f"Expected 401 for POST {url}, got {res.status_code}"


def test_login_validation_password_required_and_rate_limit():
    reset_all_login_rate_limits()
    c = _new_client()

    # Passwordless role-only & empty body login disabled
    r_role = c.post("/api/v1/auth/login", json={"role": "admin"})
    assert r_role.status_code == 401

    r_nopw = c.post("/api/v1/auth/login", json={"username_or_email": "admin@ayushbridge.org"})
    assert r_nopw.status_code == 401

    # Demo login disabled unless DEMO_MODE=true
    r_demo = c.post("/api/v1/auth/demo-login", json={"user_id": "usr-001"})
    assert r_demo.status_code == 404

    # Wrong password rejected (401), same message as unknown user
    r_bad_pw = c.post("/api/v1/auth/login", json={
        "username_or_email": "a.sharma@ayushbridge.org",
        "password": "WrongPassword!1",
    })
    r_bad_user = c.post("/api/v1/auth/login", json={
        "username_or_email": "nobody@ayushbridge.org",
        "password": "WrongPassword!1",
    })
    assert r_bad_pw.status_code == 401
    assert r_bad_user.status_code == 401
    assert r_bad_pw.json()["detail"] == r_bad_user.json()["detail"]

    # Repeated failures trigger rate limiting (429)
    target_email = "ratelimit.check@ayushbridge.org"
    for _ in range(settings.LOGIN_MAX_ATTEMPTS):
        c.post("/api/v1/auth/login", json={"username_or_email": target_email, "password": "bad"})
    r_limited = c.post("/api/v1/auth/login", json={"username_or_email": target_email, "password": "bad"})
    assert r_limited.status_code == 429
    assert "Retry-After" in r_limited.headers
    reset_all_login_rate_limits()


def test_login_cookie_rbac_refresh_logout_and_expiry():
    reset_all_login_rate_limits()

    # 1. Normal practitioner signs in
    user_client = _new_client()
    login_res = user_client.post("/api/v1/auth/login", json={
        "username_or_email": "a.sharma@ayushbridge.org",
        "password": "ayushbridge2026",
    })
    assert login_res.status_code == 200
    assert login_res.json()["redirect_to"] == "/user"
    cookie_header = login_res.headers.get("set-cookie", "")
    assert settings.SESSION_COOKIE_NAME in cookie_header
    assert "httponly" in cookie_header.lower()
    assert "samesite=lax" in cookie_header.lower()

    # Refresh / cookie-based access works without localStorage or Bearer header
    assert user_client.get("/api/v1/auth/me").status_code == 200
    root_redir = user_client.get("/", follow_redirects=False)
    assert root_redir.status_code == 302 and root_redir.headers["location"] == "/user"
    login_redir = user_client.get("/login", follow_redirects=False)
    assert login_redir.status_code == 302 and login_redir.headers["location"] == "/user"
    assert user_client.get("/user", follow_redirects=False).status_code == 200
    assert user_client.get("/chatbot", follow_redirects=False).status_code == 200
    assert user_client.get("/terminology", follow_redirects=False).status_code == 200
    assert user_client.get("/api/v1/terminology/search?q=Amavata").status_code == 200

    # Cookie-only mutating request WITHOUT CSRF token must be rejected (HTTP 403)
    csrf_blocked = user_client.post("/api/v1/ai-assistant/query", json={"message": "What is TM2?"})
    assert csrf_blocked.status_code == 403

    # Cookie-only mutating request WITH valid X-CSRF-Token succeeds (HTTP 200)
    csrf_tok = user_client.cookies.get(settings.CSRF_COOKIE_NAME)
    assert csrf_tok
    assert user_client.post(
        "/api/v1/ai-assistant/query",
        json={"message": "What is TM2?"},
        headers={"X-CSRF-Token": csrf_tok},
    ).status_code == 200

    # Normal user accessing admin page & admin endpoints -> HTTP 403
    admin_page_forbidden = user_client.get("/admin", follow_redirects=False)
    assert admin_page_forbidden.status_code == 403
    assert user_client.get("/api/v1/admin/dashboard").status_code == 403
    assert user_client.get("/api/v1/analytics/audit-logs").status_code == 403
    assert user_client.get("/api/v1/auth/users").status_code == 403

    # 2. Logout invalidates session on server and blocks subsequent requests (even if old token/cookie replayed)
    captured_token = login_res.json()["token"]
    logout_res = user_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_tok})
    assert logout_res.status_code == 200

    # Cookie removed + subsequent page access redirects to login
    assert user_client.get("/user", follow_redirects=False).status_code == 302
    assert user_client.get("/dashboard", follow_redirects=False).status_code == 302
    assert user_client.get("/api/v1/auth/me").status_code == 401

    # Replaying old Bearer token or old cookie also rejected (401) due to server-side revocation
    replay_res = _new_client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {captured_token}"})
    assert replay_res.status_code == 401

    # 3. Admin signs in -> allowed on /admin & /api/v1/admin/*
    admin_client = _new_client()
    adm_login = admin_client.post("/api/v1/auth/login", json={
        "username_or_email": "admin@ayushbridge.org",
        "password": "ayushbridge2026",
    })
    assert adm_login.status_code == 200
    assert adm_login.json()["redirect_to"] == "/admin"

    adm_page = admin_client.get("/admin", follow_redirects=False)
    assert adm_page.status_code == 200
    assert "no-store" in adm_page.headers.get("cache-control", "").lower()
    assert "mbharathchandrareddy" not in adm_page.text
    assert "bobby123" not in adm_page.text
    assert admin_client.get("/api/v1/admin/dashboard").status_code == 200
    assert admin_client.get("/api/v1/analytics/audit-logs").status_code == 200

    # 4. Expired session rejected (both API 401 and HTML 302 redirect)
    adm_me = admin_client.get("/api/v1/auth/me").json()
    sid = adm_me["user"]["session_id"]
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    con = sqlite3.connect(DB_PATH)
    con.execute("UPDATE user_sessions SET expires_at = ? WHERE session_id = ?", (past_iso, sid))
    con.commit()
    con.close()

    assert admin_client.get("/api/v1/auth/me").status_code == 401
    expired_admin_page = admin_client.get("/admin", follow_redirects=False)
    assert expired_admin_page.status_code == 302
    assert "/login" in expired_admin_page.headers["location"]
