import atexit
import hmac
import logging
import os
import secrets
import sqlite3
import time
from typing import Optional
from urllib.parse import quote, urlparse
from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from backend.config import settings, validate_production_config
from backend.data.healthcare_db import close_pooled_connections, get_db_path
from backend.services.perf_monitor import perf_monitor

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL, logging.INFO),
    format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":%(message)r}',
)
_logger = logging.getLogger("ayushbridge.app")

atexit.register(close_pooled_connections)
from backend.routers import (
    fhir_terminology,
    condition,
    search,
    auth,
    patients,
    verifications,
    analytics,
    ai_lab,
    ai_assistant,
    billing,
    admin,
    user,
    patient_portal
)
from backend.services.security import (
    ensure_session_tables,
    get_authenticated_user_from_request,
    get_current_user,
    require_roles,
)
from backend.services.terminology_engine import terminology_engine

BASE_DIR = os.path.dirname(os.path.dirname(__file__))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
USER_DIR = os.path.join(FRONTEND_DIR, "user")
PATIENT_DIR = os.path.join(FRONTEND_DIR, "patient")
ADMIN_DIR = os.path.join(FRONTEND_DIR, "admin")
SHARED_DIR = os.path.join(FRONTEND_DIR, "shared")
LOGIN_INDEX = os.path.join(FRONTEND_DIR, "login.html")
USER_INDEX = os.path.join(USER_DIR, "index.html")
PATIENT_INDEX = os.path.join(PATIENT_DIR, "index.html")
ADMIN_INDEX = os.path.join(ADMIN_DIR, "index.html")
PRIVACY_INDEX = os.path.join(FRONTEND_DIR, "privacy.html")
TERMS_INDEX = os.path.join(FRONTEND_DIR, "terms.html")
MANIFEST_PATH = os.path.join(FRONTEND_DIR, "manifest.json")
SW_PATH = os.path.join(FRONTEND_DIR, "sw.js")
LEGACY_INDEX = os.path.join(FRONTEND_DIR, "index.html")
CSS_PATH = os.path.join(FRONTEND_DIR, "styles.css")
ZIP_PATH = os.path.join(BASE_DIR, "AYUSHBridge_Codebase.zip")
JS_DIR = os.path.join(FRONTEND_DIR, "js")

NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}

ensure_session_tables()

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="""
# AYUSHBridge: FHIR R4 Smart Terminology Mapping & Dual-Coding Platform

A comprehensive healthcare terminology platform aligning Indian traditional medicine terminologies 
(**NAMASTE: Ayurveda, Siddha, Unani**) with **WHO ICD-11 Chapter 26 (Traditional Medicine Module 2 - TM2)** 
and modern biomedical ICD-11 codes for the **Ayushman Bharat Digital Mission (ABDM)**.

### Platform Capabilities:
- **Smart Terminology Search:** FTS5 multilingual search across Sanskrit, Tamil, Arabic, and English.
- **AI-Powered Dual Coding:** Automated binding of NAMASTE, ICD-11 TM2, and Biomedical MMS.
- **Human-in-the-Loop Verification:** Three-stage review workflow (Pending -> Under Review -> Approved/Rejected).
- **Patient Management & EHR:** Full longitudinal records with ABDM ABHA ID and FHIR R4 Bundle exports.
- **AI Evaluation Lab:** Rigorous academic benchmark comparison of Top-1/Top-3 accuracy and F1 scores.
- **Clinical AI Assistant:** Grounded clinical guidance without hallucinations.
    """,
    docs_url="/docs",
    redoc_url="/redoc"
)

# Enable strict CORS using configurable ALLOWED_ORIGINS (resisting credential leakage)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_CSRF_EXEMPT_PATHS = {
    f"{settings.API_V1_PREFIX}/auth/login",
    f"{settings.API_V1_PREFIX}/auth/register",
    f"{settings.API_V1_PREFIX}/auth/forgot-password",
    f"{settings.API_V1_PREFIX}/auth/reset-password",
    f"{settings.API_V1_PREFIX}/auth/demo-login",
}


_STATIC_ASSET_PREFIXES = ("/shared/", "/user-assets/", "/patient-assets/", "/admin-assets/", "/js/")


def _normalize_metric_path(path: str) -> str:
    if path.startswith(_STATIC_ASSET_PREFIXES):
        return "/static/*"
    return path


@app.middleware("http")
async def csrf_and_security_headers(request: Request, call_next):
    """
    Protect cookie-authenticated state-changing requests against CSRF,
    record per-route performance telemetry, and attach security/caching headers.
    """
    req_id = request.headers.get("x-request-id") or f"req-{secrets.token_hex(6)}"
    t0 = time.perf_counter()
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path not in _CSRF_EXEMPT_PATHS:
        sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch_site == "cross-site":
            return JSONResponse({"detail": "CSRF protection: cross-site request rejected."}, status_code=403)

        origin = request.headers.get("origin")
        if origin and origin != "null":
            req_host = (request.headers.get("host") or "").lower()
            origin_netloc = urlparse(origin).netloc.lower()
            allowed_hosts = {urlparse(o).netloc.lower() for o in settings.ALLOWED_ORIGINS}
            if req_host:
                allowed_hosts.add(req_host)
            if origin_netloc and origin_netloc not in allowed_hosts:
                return JSONResponse({"detail": "CSRF protection: untrusted origin rejected."}, status_code=403)

        auth_header = request.headers.get("authorization") or ""
        has_cookie_session = bool(request.cookies.get(settings.SESSION_COOKIE_NAME))
        if has_cookie_session and not auth_header.startswith("Bearer "):
            csrf_cookie = request.cookies.get(settings.CSRF_COOKIE_NAME) or ""
            csrf_header = request.headers.get("x-csrf-token") or ""
            if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
                return JSONResponse(
                    {"detail": "CSRF verification failed. Missing or invalid X-CSRF-Token."},
                    status_code=403,
                )

    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    perf_monitor.record_http_request(request.method, _normalize_metric_path(request.url.path), response.status_code, elapsed_ms)
    response.headers.setdefault("X-Request-ID", req_id)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(self), geolocation=()")
    if request.url.path.startswith(_STATIC_ASSET_PREFIXES) and response.status_code == 200:
        response.headers.setdefault("Cache-Control", "no-cache, must-revalidate")
    if not request.url.path.startswith(_STATIC_ASSET_PREFIXES):
        _logger.info('"%s %s -> %s (%.1fms) [%s]"', request.method, request.url.path, response.status_code, elapsed_ms, req_id)
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Prevent internal Python tracebacks from leaking in API responses."""
    _logger.exception("Unhandled error on %s %s: %s", request.method, request.url.path, type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred. Reference logged for administrator review."},
    )

# Mount FHIR standard root routes
app.include_router(fhir_terminology.router)

# Mount Application API routes under /api/v1
app.include_router(condition.router, prefix=settings.API_V1_PREFIX)
app.include_router(search.router, prefix=settings.API_V1_PREFIX)
app.include_router(auth.router, prefix=settings.API_V1_PREFIX)
app.include_router(patients.router, prefix=settings.API_V1_PREFIX)
app.include_router(verifications.router, prefix=settings.API_V1_PREFIX)
app.include_router(analytics.router, prefix=settings.API_V1_PREFIX)
app.include_router(ai_lab.router, prefix=settings.API_V1_PREFIX)
app.include_router(ai_assistant.router, prefix=settings.API_V1_PREFIX)
app.include_router(billing.router, prefix=settings.API_V1_PREFIX)
app.include_router(user.router, prefix=settings.API_V1_PREFIX)
app.include_router(admin.router, prefix=settings.API_V1_PREFIX)
app.include_router(patient_portal.router, prefix=settings.API_V1_PREFIX)

def _safe_next_url(next_url: Optional[str], role: str) -> str:
    """Validate optional post-login redirect target and prevent open redirects or unauthorized routing."""
    if role == "admin":
        default_target = "/admin"
    elif role == "patient":
        default_target = "/patient"
    else:
        default_target = "/user"
    if not next_url or not isinstance(next_url, str):
        return default_target
    candidate = next_url.strip()
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return default_target
    if candidate.startswith("/login") or candidate.startswith("/api/"):
        return default_target
    if candidate.startswith("/admin") and role != "admin":
        return default_target
    if role == "patient" and (candidate.startswith("/user") or candidate in ("/terminology", "/dual-coding", "/fhir-generator", "/patients")):
        return "/patient"
    return candidate


def _login_redirect_for(request: Request) -> RedirectResponse:
    next_path = request.url.path or "/"
    if next_path in ("/", ""):
        target = "/login"
    else:
        target = f"/login?next={quote(next_path, safe='/')}"
    return RedirectResponse(url=target, status_code=302, headers=NO_CACHE_HEADERS)


@app.get("/user-assets/index.html", include_in_schema=False)
@app.get("/patient-assets/index.html", include_in_schema=False)
@app.get("/admin-assets/index.html", include_in_schema=False)
async def block_direct_static_html(request: Request):
    """Prevent bypassing auth middleware by opening static HTML paths directly."""
    if request.url.path.startswith("/admin-assets"):
        target = "/admin"
    elif request.url.path.startswith("/patient-assets"):
        target = "/patient"
    else:
        target = "/user"
    auth_user = get_authenticated_user_from_request(request)
    if not auth_user:
        return RedirectResponse(url=f"/login?next={quote(target, safe='/')}", status_code=302, headers=NO_CACHE_HEADERS)
    return RedirectResponse(url=target, status_code=302, headers=NO_CACHE_HEADERS)


# Mount frontend shared and static assets
if os.path.exists(SHARED_DIR):
    app.mount("/shared", StaticFiles(directory=SHARED_DIR), name="shared")
if os.path.exists(USER_DIR):
    app.mount("/user-assets", StaticFiles(directory=USER_DIR), name="user_assets")
if os.path.exists(PATIENT_DIR):
    app.mount("/patient-assets", StaticFiles(directory=PATIENT_DIR), name="patient_assets")
if os.path.exists(ADMIN_DIR):
    app.mount("/admin-assets", StaticFiles(directory=ADMIN_DIR), name="admin_assets")
if os.path.exists(JS_DIR):
    app.mount("/js", StaticFiles(directory=JS_DIR), name="js")


@app.get(f"{settings.API_V1_PREFIX}/public-config", tags=["System Status"])
async def get_public_runtime_config(request: Request):
    """Expose non-secret public runtime config (API base, helpline, supported languages)."""
    return {
        "api_base": settings.FRONTEND_API_BASE,
        "public_base_url": settings.PUBLIC_BASE_URL or str(request.base_url).rstrip("/"),
        "emergency_helpline": settings.EMERGENCY_HELPLINE,
        "version": settings.VERSION,
    }


@app.get("/manifest.json", include_in_schema=False)
async def serve_pwa_manifest():
    if os.path.exists(MANIFEST_PATH):
        return FileResponse(MANIFEST_PATH, media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})
    return JSONResponse({"name": settings.PROJECT_NAME})


@app.get("/sw.js", include_in_schema=False)
async def serve_service_worker():
    if os.path.exists(SW_PATH):
        return FileResponse(SW_PATH, media_type="application/javascript", headers={"Cache-Control": "no-cache, must-revalidate", "Service-Worker-Allowed": "/"})
    return Response(content="", media_type="application/javascript")


@app.get("/privacy", include_in_schema=False)
async def serve_privacy_policy():
    if os.path.exists(PRIVACY_INDEX):
        return FileResponse(PRIVACY_INDEX, headers={"Cache-Control": "no-cache"})
    return HTMLResponse("<h1>AYUSHBridge Privacy Notice</h1>")


@app.get("/terms", include_in_schema=False)
async def serve_terms_of_service():
    if os.path.exists(TERMS_INDEX):
        return FileResponse(TERMS_INDEX, headers={"Cache-Control": "no-cache"})
    return HTMLResponse("<h1>AYUSHBridge Terms of Service</h1>")


@app.get("/favicon.ico", include_in_schema=False)
async def serve_favicon():
    """Return compact inline SVG favicon so browsers never log 404 console errors."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<rect width="64" height="64" rx="16" fill="#0369a1"/>'
        '<text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle" font-size="34">🌿</text>'
        "</svg>"
    )
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/login", include_in_schema=False)
async def serve_login_page(request: Request, next: Optional[str] = None):
    """Serves the Mandatory Sign-In page or redirects already authenticated sessions."""
    auth_user = get_authenticated_user_from_request(request)
    if auth_user:
        return RedirectResponse(
            url=_safe_next_url(next, auth_user["role"]),
            status_code=302,
            headers=NO_CACHE_HEADERS,
        )
    resp = FileResponse(LOGIN_INDEX, headers=NO_CACHE_HEADERS)
    if request.cookies.get(settings.SESSION_COOKIE_NAME):
        resp.delete_cookie(key=settings.SESSION_COOKIE_NAME, path="/", httponly=True, samesite="lax")
    if request.cookies.get(settings.CSRF_COOKIE_NAME):
        resp.delete_cookie(key=settings.CSRF_COOKIE_NAME, path="/", samesite="lax")
    return resp


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
async def serve_root_entrypoint(request: Request):
    """
    Root entrypoint:
    - Unauthenticated visitor -> 302 redirect to /login
    - Authenticated admin -> 302 redirect to /admin
    - Authenticated practitioner/doctor/researcher -> 302 redirect to /user
    """
    auth_user = get_authenticated_user_from_request(request)
    if not auth_user:
        return RedirectResponse(url="/login", status_code=302, headers=NO_CACHE_HEADERS)
    target = "/admin" if auth_user.get("role") == "admin" else ("/patient" if auth_user.get("role") == "patient" else "/user")
    return RedirectResponse(url=target, status_code=302, headers=NO_CACHE_HEADERS)


@app.get("/patient", include_in_schema=False)
@app.get("/patient/", include_in_schema=False)
@app.get("/my-health", include_in_schema=False)
@app.get("/skin-analyzer", include_in_schema=False)
@app.get("/symptom-checker", include_in_schema=False)
@app.get("/medical-reports", include_in_schema=False)
@app.get("/appointments", include_in_schema=False)
@app.get("/find-doctor", include_in_schema=False)
async def serve_patient_portal_protected(request: Request):
    """Enforces mandatory sign-in before serving the Personal Patient Health Companion."""
    auth_user = get_authenticated_user_from_request(request)
    if not auth_user:
        return _login_redirect_for(request)
    if os.path.exists(PATIENT_INDEX):
        return FileResponse(PATIENT_INDEX, headers=NO_CACHE_HEADERS)
    return RedirectResponse(url="/user", status_code=302, headers=NO_CACHE_HEADERS)


@app.get("/user", include_in_schema=False)
@app.get("/user/", include_in_schema=False)
@app.get("/dashboard", include_in_schema=False)
@app.get("/chatbot", include_in_schema=False)
@app.get("/terminology", include_in_schema=False)
@app.get("/dual-coding", include_in_schema=False)
@app.get("/fhir-generator", include_in_schema=False)
@app.get("/patients", include_in_schema=False)
@app.get("/history", include_in_schema=False)
async def serve_user_portal_protected(request: Request):
    """Enforces mandatory sign-in before serving any User Portal or clinical view."""
    auth_user = get_authenticated_user_from_request(request)
    if not auth_user:
        return _login_redirect_for(request)
    if os.path.exists(USER_INDEX):
        return FileResponse(USER_INDEX, headers=NO_CACHE_HEADERS)
    if os.path.exists(LEGACY_INDEX):
        return FileResponse(LEGACY_INDEX, headers=NO_CACHE_HEADERS)
    return {
        "service": settings.PROJECT_NAME,
        "status": "running",
        "documentation": "/docs",
        "version": settings.VERSION,
    }


@app.get("/admin", include_in_schema=False)
@app.get("/admin/", include_in_schema=False)
async def serve_admin_portal(request: Request):
    """Dedicated Creator / Admin Portal route strictly guarded by session auth + admin role."""
    auth_user = get_authenticated_user_from_request(request)
    if not auth_user:
        return RedirectResponse(url="/login?next=/admin", status_code=302, headers=NO_CACHE_HEADERS)
    if auth_user.get("role") != "admin":
        denied_html = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>403 Access Denied | AYUSHBridge</title>
<style>body{font-family:Inter,system-ui,sans-serif;background:#f5f7fb;color:#142b4a;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:1rem}
.card{max-width:440px;width:100%;background:#fff;border:1px solid #e2e8f0;border-radius:1.25rem;padding:2rem;text-align:center;box-shadow:0 10px 25px rgba(20,43,74,.08)}
h1{font-size:1.25rem;margin:.5rem 0}p{font-size:.875rem;color:#64748b;line-height:1.5}
a{display:inline-block;margin-top:1rem;padding:.65rem 1.25rem;border-radius:.75rem;background:#0284c7;color:#fff;text-decoration:none;font-weight:700;font-size:.8rem}</style></head>
<body><div class="card"><div style="font-size:2rem">🛡️</div><h1>403 — Administrator Access Required</h1>
<p>Your account does not have executive administrator privileges to view the Central Administration Portal.</p>
<a href="/user">Return to Authorized User Portal</a></div></body></html>"""
        return HTMLResponse(content=denied_html, status_code=403, headers=NO_CACHE_HEADERS)
    if os.path.exists(ADMIN_INDEX):
        return FileResponse(ADMIN_INDEX, headers=NO_CACHE_HEADERS)
    return {
        "service": "AYUSHBridge Admin Portal",
        "status": "Admin portal index is being prepared."
    }


@app.get("/styles.css", include_in_schema=False)
async def serve_styles():
    if os.path.exists(CSS_PATH):
        return FileResponse(CSS_PATH, media_type="text/css", headers={"Cache-Control": "no-cache, must-revalidate"})
    return Response(content="", media_type="text/css")


@app.get("/health", tags=["System Status"])
async def health_check():
    return {
        "status": "healthy",
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "fhir_version": "R4 (4.0.1)",
        "loaded_concepts": len(terminology_engine.records)
    }


@app.get("/health/ready", tags=["System Status"], summary="Production Readiness & Integrity Check")
async def readiness_check():
    db_ok = False
    try:
        con = sqlite3.connect(get_db_path())
        db_ok = con.execute("PRAGMA quick_check").fetchone() == ("ok",)
        con.close()
    except Exception:
        db_ok = False
    prod_warnings = validate_production_config()
    return {
        "status": "ready" if db_ok and len(terminology_engine.records) > 0 else "degraded",
        "environment": settings.AYUSH_ENV,
        "sqlite_ok": db_ok,
        "loaded_mappings": len(terminology_engine.records),
        "total_namaste_codes": len(terminology_engine.all_codes),
        "production_config_issues": prod_warnings,
    }


@app.get(
    "/health/mongodb",
    tags=["System Status"],
    dependencies=[Depends(require_roles(["admin"]))],
    summary="MongoDB Atlas Connection Health Check",
)
async def mongodb_health_check():
    from backend.database import check_mongodb_health

    return check_mongodb_health()


@app.get(
    "/download/codebase.zip",
    tags=["Export & Download"],
    dependencies=[Depends(require_roles(["admin"]))],
    summary="Download complete AYUSHBridge project ZIP archive (Admin Only)",
)
async def download_codebase_zip():
    if os.path.exists(ZIP_PATH):
        return FileResponse(
            ZIP_PATH,
            media_type="application/zip",
            filename="AYUSHBridge_Codebase.zip"
        )
    return {"error": "Zip archive not found"}


@app.get(
    f"{settings.API_V1_PREFIX}/stats",
    tags=["System Status"],
    dependencies=[Depends(get_current_user)],
)
async def terminology_stats():
    ayurveda_count = sum(1 for r in terminology_engine.records if r.system_type == "Ayurveda")
    siddha_count = sum(1 for r in terminology_engine.records if r.system_type == "Siddha")
    unani_count = sum(1 for r in terminology_engine.records if r.system_type == "Unani")

    return {
        "total_terminologies": len(terminology_engine.records),
        "systems": {
            "Ayurveda": ayurveda_count,
            "Siddha": siddha_count,
            "Unani": unani_count
        },
        "target_standards": [
            "NAMASTE Portal (Ayush)",
            "WHO ICD-11 Traditional Medicine Module 2 (TM2)",
            "WHO ICD-11 Biomedicine (MMS)"
        ]
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host=settings.HOST, port=settings.PORT, reload=False)
