import hashlib
import logging
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends, Header, Request, Response, status
from pydantic import BaseModel
from backend.config import settings
from backend.data.healthcare_db import get_db_connection
from backend.services.security import (
    hash_password,
    verify_password,
    needs_password_rehash,
    create_jwt_token,
    get_current_user,
    require_roles,
    check_login_rate_limit,
    record_login_failure,
    clear_login_failures,
    create_user_session,
    revoke_session,
    extract_token_from_request,
    log_audit_event,
    log_user_activity,
)

_logger = logging.getLogger("ayushbridge.auth")
router = APIRouter(prefix="/auth", tags=["Authentication & User Management"])


def _client_ip(request: Optional[Request]) -> str:
    if request is not None and request.client:
        return request.client.host or "local"
    return "local"


def _set_auth_cookie(
    response: Optional[Response],
    token: str,
    ttl_seconds: int,
    request: Optional[Request] = None,
    persistent: bool = True,
) -> None:
    """Attach HttpOnly session cookie and SameSite CSRF double-submit cookie to HTTP response."""
    if response is None:
        return
    is_https = settings.COOKIE_SECURE or bool(
        request is not None and (request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
    )
    cookie_kwargs = dict(httponly=True, samesite="lax", secure=is_https, path="/")
    csrf_kwargs = dict(httponly=False, samesite="lax", secure=is_https, path="/")
    if persistent:
        cookie_kwargs["max_age"] = ttl_seconds
        csrf_kwargs["max_age"] = ttl_seconds

    response.set_cookie(key=settings.SESSION_COOKIE_NAME, value=token, **cookie_kwargs)
    response.set_cookie(key=settings.CSRF_COOKIE_NAME, value=secrets.token_urlsafe(24), **csrf_kwargs)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"


class UserProfile(BaseModel):
    id: str
    tenant_id: str
    username: str
    email: str
    full_name: str
    role: str
    hospital_name: str
    registration_id: Optional[str] = None
    is_active: bool = True
    created_at: str


class LoginRequest(BaseModel):
    username_or_email: Optional[str] = None
    password: Optional[str] = None
    username: Optional[str] = None
    remember_me: bool = False


class DemoLoginRequest(BaseModel):
    user_id: str = "usr-001"


class LoginResponse(BaseModel):
    token: str
    token_type: str = "Bearer"
    expires_in: int = 3600
    user: UserProfile
    tenant_tier: str = "enterprise"
    redirect_to: str = "/user"
    message: str


class RegisterRequest(BaseModel):
    full_name: str
    email: str
    password: str
    confirm_password: Optional[str] = None
    role: str = "patient"
    hospital_name: Optional[str] = "Personal Health Account"
    registration_id: Optional[str] = None
    age: Optional[int] = 30
    gender: Optional[str] = "Other"
    abha_id: Optional[str] = None
    preferred_language: Optional[str] = "en"


class ForgotPasswordRequest(BaseModel):
    email: str


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class UpdateProfileRequest(BaseModel):
    full_name: Optional[str] = None
    hospital_name: Optional[str] = None
    registration_id: Optional[str] = None


@router.get(
    "/users",
    response_model=List[UserProfile],
    dependencies=[Depends(require_roles(["admin"]))],
    summary="List Verified Users for Directory (Admin Only)",
)
async def list_users():
    """Returns directory of active clinical profiles."""
    con = get_db_connection()
    rows = con.execute("""
        SELECT id, tenant_id, username, email, full_name, role, hospital_name, registration_id, is_active, created_at
        FROM users WHERE is_active = 1
    """).fetchall()

    return [
        UserProfile(
            id=r[0],
            tenant_id=r[1],
            username=r[2],
            email=r[3],
            full_name=r[4],
            role=r[5],
            hospital_name=r[6],
            registration_id=r[7],
            is_active=bool(r[8]),
            created_at=r[9],
        )
        for r in rows
    ]


@router.post("/login", response_model=LoginResponse, summary="Secure Cryptographic Login with Mandatory Password & Session Cookie")
async def login(
    req: LoginRequest,
    request: Request = None,
    response: Response = None,
):
    """
    Authenticate user via Email/Username and PBKDF2-HMAC-SHA256 Password.
    Enforces per-IP and per-account rate limiting, server-side sessions, automatic hash upgrade,
    and HttpOnly + CSRF cookie issuance.
    """
    identifier = (req.username_or_email or req.username or "").strip().lower()
    client_ip = _client_ip(request)
    user_agent = request.headers.get("user-agent", "") if request is not None else ""
    acct_rate_key = f"login:{client_ip}:{identifier or 'unknown'}"
    ip_rate_key = f"login-ip:{client_ip}"

    retry_after = check_login_rate_limit(acct_rate_key) or check_login_rate_limit(ip_rate_key)
    if retry_after is not None:
        log_audit_event(
            user_id="anonymous",
            user_name=identifier or "unknown",
            user_role="anonymous",
            action="LOGIN_LOCKED",
            details=f"Rate limit triggered for login identifier '{identifier or 'unknown'}' from IP {client_ip}.",
            entity_type="Auth",
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed sign-in attempts. Please wait {retry_after} seconds and try again.",
            headers={"Retry-After": str(retry_after)},
        )

    if not identifier or not req.password:
        record_login_failure(acct_rate_key)
        record_login_failure(ip_rate_key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/username or password.",
        )

    con = get_db_connection()
    row = con.execute(
        """
        SELECT u.id, u.tenant_id, u.username, u.email, u.password_hash, u.full_name,
               u.role, u.hospital_name, u.registration_id, u.is_active, u.created_at,
               t.tier, COALESCE(u.token_version, 1)
        FROM users u
        LEFT JOIN tenants t ON u.tenant_id = t.id
        WHERE (LOWER(u.username) = ? OR LOWER(u.email) = ?) AND u.is_active = 1
        """,
        (identifier, identifier),
    ).fetchone()

    if not row or not verify_password(req.password, row[4]):
        record_login_failure(acct_rate_key)
        record_login_failure(ip_rate_key)
        log_audit_event(
            user_id="anonymous",
            user_name=identifier or "unknown",
            user_role="anonymous",
            action="LOGIN_FAILED",
            details=f"Authentication failed for identifier '{identifier}' from IP {client_ip}.",
            entity_type="Auth",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/username or password.",
        )

    clear_login_failures(acct_rate_key)
    clear_login_failures(ip_rate_key)

    # Upgrade legacy 100k PBKDF2 hashes transparently to 600k pbkdf2_sha256
    if needs_password_rehash(row[4]):
        try:
            con.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(req.password), row[0]))
            con.commit()
        except Exception:
            pass

    token_version = int(row[12] or 1)
    ttl_seconds = (
        settings.REMEMBER_TOKEN_EXPIRE_MINUTES * 60
        if req.remember_me
        else settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    )

    user = UserProfile(
        id=row[0],
        tenant_id=row[1],
        username=row[2],
        email=row[3],
        full_name=row[5],
        role=row[6],
        hospital_name=row[7],
        registration_id=row[8],
        is_active=bool(row[9]),
        created_at=row[10],
    )

    session_id, ttl_seconds, _ = create_user_session(
        user_id=user.id,
        role=user.role,
        tenant_id=user.tenant_id,
        ip_address=client_ip,
        user_agent=user_agent,
        expires_in_seconds=ttl_seconds,
    )

    token = create_jwt_token(
        {
            "sub": user.id,
            "sid": session_id,
            "username": user.username,
            "role": user.role,
            "tenant_id": user.tenant_id,
            "tv": token_version,
        },
        expires_in_seconds=ttl_seconds,
    )
    _set_auth_cookie(response, token, ttl_seconds, request=request, persistent=bool(req.remember_me))

    log_user_activity(user.id, "user_login", f"Signed in as {user.username} ({user.role})")
    log_audit_event(
        user_id=user.id,
        user_name=user.full_name,
        user_role=user.role,
        action="USER_LOGIN",
        details=f"Authenticated session {session_id} initiated for '{user.username}'.",
        entity_type="Auth",
        entity_id=session_id,
        tenant_id=user.tenant_id or "ten-community",
    )

    try:
        from backend.services.mongodb_service import save_access_email
        save_access_email(
            email_type="login_alert",
            recipient_email=user.email,
            recipient_name=user.full_name,
            recipient_role=user.role,
            subject=f"AYUSHBridge Security Alert: Session Initiated ({user.role.title()})",
            body_text=f"A new authenticated session was initiated for user '{user.username}' at facility '{user.hospital_name}'.",
            facility_name=user.hospital_name,
            metadata={"user_id": user.id, "tenant_id": user.tenant_id},
        )
    except Exception:
        pass

    if user.role == "admin":
        redirect_target = "/admin"
    elif user.role == "patient":
        redirect_target = "/patient"
    else:
        redirect_target = "/user"
    return LoginResponse(
        token=token,
        token_type="Bearer",
        expires_in=ttl_seconds,
        user=user,
        tenant_tier=row[11] or "free",
        redirect_to=redirect_target,
        message=f"Welcome {user.full_name} ({user.role.replace('_', ' ').title()})",
    )


@router.post("/demo-login", response_model=LoginResponse, summary="Restricted Demonstration Login (Disabled Unless DEMO_MODE=true)")
async def demo_login(
    req: DemoLoginRequest,
    request: Request = None,
    response: Response = None,
):
    """Disabled by default (HTTP 404); when DEMO_MODE=true, disallows admin & terminology_expert."""
    if os.getenv("DEMO_MODE", "false").strip().lower() != "true":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo login endpoint is disabled.")

    con = get_db_connection()
    row = con.execute(
        """
        SELECT u.id, u.tenant_id, u.username, u.email, u.full_name,
               u.role, u.hospital_name, u.registration_id, u.is_active, u.created_at,
               t.tier, COALESCE(u.token_version, 1)
        FROM users u
        LEFT JOIN tenants t ON u.tenant_id = t.id
        WHERE u.id = ? AND u.is_active = 1
        """,
        (req.user_id,),
    ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Demo account not found.")

    if row[5] in ("admin", "terminology_expert"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo passwordless login is prohibited for privileged roles.",
        )

    user = UserProfile(
        id=row[0],
        tenant_id=row[1],
        username=row[2],
        email=row[3],
        full_name=row[4],
        role=row[5],
        hospital_name=row[6],
        registration_id=row[7],
        is_active=bool(row[8]),
        created_at=row[9],
    )

    client_ip = _client_ip(request)
    user_agent = request.headers.get("user-agent", "") if request is not None else ""
    session_id, ttl_seconds, _ = create_user_session(
        user_id=user.id,
        role=user.role,
        tenant_id=user.tenant_id,
        ip_address=client_ip,
        user_agent=user_agent,
    )

    token = create_jwt_token(
        {
            "sub": user.id,
            "sid": session_id,
            "username": user.username,
            "role": user.role,
            "tenant_id": user.tenant_id,
            "tv": int(row[11] or 1),
        },
        expires_in_seconds=ttl_seconds,
    )
    _set_auth_cookie(response, token, ttl_seconds, request=request, persistent=False)

    return LoginResponse(
        token=token,
        token_type="Bearer",
        expires_in=ttl_seconds,
        user=user,
        tenant_tier=row[10] or "free",
        redirect_to="/user",
        message=f"Signed in as {user.full_name} [{user.role.replace('_', ' ').upper()}]",
    )


@router.post("/register", response_model=LoginResponse, summary="Register New Clinical Account")
async def register(
    req: RegisterRequest,
    request: Request = None,
    response: Response = None,
):
    """
    Self-service clinical user registration.
    Security Notice: Privileged Administrator and Expert Reviewer roles cannot be self-selected.
    """
    clean_email = req.email.strip().lower()
    clean_role = req.role.strip().lower()
    full_name = req.full_name.strip()
    hospital_name = (req.hospital_name or "").strip()

    forbidden_roles = {"admin", "administrator", "terminology_expert", "system_admin"}
    if clean_role in forbidden_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Security Policy: Role '{clean_role}' requires institutional appointment and cannot be self-assigned.",
        )

    valid_roles = {"patient", "ayush_practitioner", "doctor", "researcher"}
    if clean_role not in valid_roles:
        clean_role = "patient"

    if clean_role == "patient" and not hospital_name:
        hospital_name = "Personal Health Account"

    if not full_name or len(full_name) < 2:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please enter your full name.")
    if "@" not in clean_email or "." not in clean_email.split("@", 1)[-1]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please enter a valid institutional email address.")
    if clean_role != "patient" and not hospital_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Hospital or institution name is required.")
    if len(req.password) < 8:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password must be at least 8 characters long.")
    if req.confirm_password is not None and req.password != req.confirm_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password and Confirm Password do not match.")

    con = get_db_connection()
    if con.execute("SELECT id FROM users WHERE LOWER(email) = ?", (clean_email,)).fetchone():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email address already exists.",
        )

    user_id = f"usr-{secrets.token_hex(6)}"
    base_uname = "".join(ch for ch in clean_email.split("@")[0] if ch.isalnum() or ch in "._-") or "user"
    username = f"{base_uname}.{secrets.token_hex(2)}"
    pw_hash = hash_password(req.password)
    created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tenant_id = "ten-community"
    pref_lang = (req.preferred_language or "en").strip().lower()[:10]

    con.execute(
        """
        INSERT INTO users (id, tenant_id, username, email, password_hash, full_name, role, hospital_name, registration_id, is_active, created_at, token_version, preferred_language)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 1, ?)
        """,
        (user_id, tenant_id, username, clean_email, pw_hash, full_name, clean_role, hospital_name, req.registration_id, created_at, pref_lang),
    )
    if clean_role == "patient":
        from backend.services.crypto_vault import encrypt_field
        import random

        pat_id = f"pt-{secrets.token_hex(4)}"
        raw_abha = (req.abha_id or "").strip() or f"91-{random.randint(1000, 9999)}-{random.randint(1000, 9999)}-{random.randint(1000, 9999)}"
        con.execute(
            """
            INSERT INTO patients (id, tenant_id, abha_id, name, age, gender, blood_group, created_at, owner_user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pat_id,
                tenant_id,
                encrypt_field(raw_abha),
                full_name,
                max(1, min(120, int(req.age or 30))),
                (req.gender or "Other").capitalize(),
                "O+",
                created_at,
                user_id,
            ),
        )
        for c_type, granted in (
            ("health_history_storage", 1),
            ("ai_processing", 1),
            ("external_vision_ai", 0),
            ("doctor_record_sharing", 0),
        ):
            con.execute(
                """
                INSERT OR IGNORE INTO patient_consents (id, user_id, patient_id, consent_type, granted, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (f"cns-{secrets.token_hex(5)}", user_id, pat_id, c_type, granted, created_at),
            )
    con.commit()

    user = UserProfile(
        id=user_id,
        tenant_id=tenant_id,
        username=username,
        email=clean_email,
        full_name=full_name,
        role=clean_role,
        hospital_name=hospital_name,
        registration_id=req.registration_id,
        is_active=True,
        created_at=created_at,
    )

    client_ip = _client_ip(request)
    user_agent = request.headers.get("user-agent", "") if request is not None else ""
    session_id, ttl_seconds, _ = create_user_session(
        user_id=user.id,
        role=user.role,
        tenant_id=user.tenant_id,
        ip_address=client_ip,
        user_agent=user_agent,
    )

    token = create_jwt_token(
        {
            "sub": user.id,
            "sid": session_id,
            "username": user.username,
            "role": user.role,
            "tenant_id": user.tenant_id,
            "tv": 1,
        },
        expires_in_seconds=ttl_seconds,
    )
    _set_auth_cookie(response, token, ttl_seconds, request=request, persistent=False)

    log_user_activity(user_id, "user_registration", f"New user account registered: {clean_email} ({clean_role})")
    log_audit_event(user_id, user.full_name, user.role, "USER_REGISTERED", f"Registered account {clean_email}", "User", user_id)

    try:
        from backend.services.atlas_admin_service import sync_user_to_atlas
        sync_user_to_atlas({
            "id": user_id,
            "tenant_id": tenant_id,
            "username": username,
            "email": clean_email,
            "full_name": full_name,
            "role": clean_role,
            "hospital_name": hospital_name,
            "registration_id": req.registration_id,
            "is_active": True,
            "created_at": created_at,
            "tenant_name": "Community Free",
            "consultation_count": 0,
            "chat_count": 0,
        })
    except Exception:
        pass

    try:
        from backend.services.mongodb_service import save_access_email
        save_access_email(
            email_type="welcome_access",
            recipient_email=user.email,
            recipient_name=user.full_name,
            recipient_role=user.role,
            subject=f"AYUSHBridge Access Granted - {user.role.replace('_', ' ').title()} Workspace",
            body_text=f"Welcome {user.full_name}. Your account has been provisioned with facility '{user.hospital_name}'.",
            facility_name=user.hospital_name,
            metadata={"user_id": user.id, "registration_id": user.registration_id},
        )
    except Exception:
        pass

    reg_redirect = "/patient" if clean_role == "patient" else "/user"
    return LoginResponse(
        token=token,
        token_type="Bearer",
        expires_in=ttl_seconds,
        user=user,
        tenant_tier="free",
        redirect_to=reg_redirect,
        message=f"Account created successfully. Welcome {user.full_name}!",
    )


@router.get("/me", summary="Get Authenticated User Profile & Active Session")
async def get_my_profile(
    request: Request,
    response: Response,
    current_user: dict = Depends(get_current_user),
):
    """Returns verified profile and ensures CSRF double-submit cookie exists."""
    if not request.cookies.get(settings.CSRF_COOKIE_NAME):
        is_https = settings.COOKIE_SECURE or bool(
            request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        )
        response.set_cookie(
            key=settings.CSRF_COOKIE_NAME,
            value=secrets.token_urlsafe(24),
            httponly=False,
            samesite="lax",
            secure=is_https,
            path="/",
        )
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return {
        "status": "authenticated",
        "user": current_user,
    }


@router.post("/forgot-password", summary="Initiate Password Reset Request")
async def forgot_password(req: ForgotPasswordRequest, request: Request = None):
    """
    Generate SHA-256 hashed single-use password reset token with 2-hour expiry.
    Never exposes the reset token in HTTP responses; delivers via mail logger service.
    """
    clean_email = req.email.strip().lower()
    client_ip = _client_ip(request)
    rate_key = f"forgot:{client_ip}:{clean_email}"
    retry_after = check_login_rate_limit(rate_key)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many password reset requests. Wait {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )
    record_login_failure(rate_key)

    generic_response = {
        "status": "success",
        "message": "If an active account exists with this email address, password reset instructions have been dispatched.",
        "expires_in_hours": 2,
    }

    con = get_db_connection()
    user_row = con.execute(
        "SELECT id, full_name FROM users WHERE LOWER(email) = ? AND is_active = 1",
        (clean_email,),
    ).fetchone()
    if not user_row:
        return generic_response

    user_id, full_name = user_row[0], user_row[1]
    reset_token = f"rst-{secrets.token_hex(24)}"
    token_hash = hashlib.sha256(reset_token.encode("utf-8")).hexdigest()
    now_dt = datetime.now(timezone.utc)
    expires_at = (now_dt + timedelta(hours=2)).isoformat()
    now_iso = now_dt.isoformat()

    # Invalidate older unused tokens for this user
    con.execute("UPDATE password_reset_tokens SET used = 1 WHERE user_id = ? AND used = 0", (user_id,))
    con.execute(
        """
        INSERT INTO password_reset_tokens (user_id, token, expires_at, used, created_at)
        VALUES (?, ?, ?, 0, ?)
        """,
        (user_id, token_hash, expires_at, now_iso),
    )
    con.commit()

    log_user_activity(user_id, "password_reset_requested", "Password reset requested")

    if settings.DEMO_MODE:
        _logger.info("[DEMO_MODE] Password reset token generated for %s: %s", clean_email, reset_token)

    pub_base = settings.PUBLIC_BASE_URL or (str(request.base_url).rstrip("/") if request is not None else "")
    reset_url_hint = f" at {pub_base}/login" if pub_base else ""
    try:
        from backend.services.mongodb_service import save_access_email
        save_access_email(
            email_type="password_reset",
            recipient_email=clean_email,
            recipient_name=full_name,
            recipient_role="patient_or_clinician",
            subject="AYUSHBridge: One-Time Password Reset Access Token",
            body_text=f"Use this single-use reset token within 2 hours{reset_url_hint}: {reset_token}",
            metadata={"user_id": user_id, "expires_at": expires_at, "public_base_url": pub_base},
        )
    except Exception:
        pass

    return generic_response


@router.post("/reset-password", summary="Reset Password Using Verification Token")
async def reset_password(req: ResetPasswordRequest, request: Request = None):
    """Reset user password using SHA-256 verification of single-use token and invalidate existing sessions."""
    client_ip = _client_ip(request)
    rate_key = f"reset:{client_ip}"
    retry_after = check_login_rate_limit(rate_key)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many reset attempts. Please wait {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    if len(req.new_password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters long.")

    submitted = req.token.strip()
    token_hash = hashlib.sha256(submitted.encode("utf-8")).hexdigest()
    con = get_db_connection()
    token_row = con.execute(
        """
        SELECT id, user_id, expires_at, used FROM password_reset_tokens
        WHERE token = ? AND used = 0
        """,
        (token_hash,),
    ).fetchone()

    if not token_row:
        record_login_failure(rate_key)
        raise HTTPException(status_code=400, detail="Invalid or expired reset token.")

    token_id, user_id, expires_at, _ = token_row
    exp_dt = datetime.fromisoformat(expires_at)
    if exp_dt.tzinfo is None:
        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
    if exp_dt < datetime.now(timezone.utc):
        record_login_failure(rate_key)
        con.execute("UPDATE password_reset_tokens SET used = 1 WHERE id = ?", (token_id,))
        con.commit()
        raise HTTPException(status_code=400, detail="Reset token has expired. Please request a new one.")

    new_hash = hash_password(req.new_password)
    now_iso = datetime.now(timezone.utc).isoformat()
    con.execute(
        "UPDATE users SET password_hash = ?, token_version = COALESCE(token_version, 1) + 1 WHERE id = ?",
        (new_hash, user_id),
    )
    con.execute("UPDATE password_reset_tokens SET used = 1 WHERE user_id = ? AND used = 0", (user_id,))
    con.execute("UPDATE user_sessions SET revoked = 1, revoked_at = ? WHERE user_id = ?", (now_iso, user_id))
    con.commit()

    clear_login_failures(rate_key)
    log_user_activity(user_id, "password_reset_completed", "Password reset completed via token")
    log_audit_event(user_id, "User", "user", "PASSWORD_RESET", "Password reset completed and active sessions revoked", "User", user_id)

    return {
        "status": "success",
        "message": "Password has been successfully updated. You may now log in with your new password.",
    }


@router.put("/profile", summary="Update User Profile Information")
async def update_profile(req: UpdateProfileRequest, current_user: dict = Depends(get_current_user)):
    """Update profile details for the authenticated user."""
    user_id = current_user["id"]
    con = get_db_connection()

    updates = []
    params = []
    if req.full_name is not None and req.full_name.strip():
        updates.append("full_name = ?")
        params.append(req.full_name.strip())
    if req.hospital_name is not None and req.hospital_name.strip():
        updates.append("hospital_name = ?")
        params.append(req.hospital_name.strip())
    if req.registration_id is not None:
        updates.append("registration_id = ?")
        params.append(req.registration_id.strip())

    if updates:
        params.append(user_id)
        con.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)
        con.commit()

    updated = con.execute(
        """
        SELECT id, tenant_id, username, email, full_name, role, hospital_name, registration_id, is_active, created_at
        FROM users WHERE id = ?
        """,
        (user_id,),
    ).fetchone()

    log_user_activity(user_id, "profile_updated", "User updated personal profile information")

    return {
        "status": "success",
        "message": "Profile updated successfully.",
        "user": {
            "id": updated[0],
            "tenant_id": updated[1],
            "username": updated[2],
            "email": updated[3],
            "full_name": updated[4],
            "role": updated[5],
            "hospital_name": updated[6],
            "registration_id": updated[7],
            "is_active": bool(updated[8]),
            "created_at": updated[9],
        },
    }


@router.post("/change-password", summary="Change Password for Authenticated User")
async def change_password(req: ChangePasswordRequest, current_user: dict = Depends(get_current_user)):
    """Change password with verification of existing password and revoke prior tokens."""
    user_id = current_user["id"]
    if len(req.new_password) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters long.")

    con = get_db_connection()
    row = con.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row or not verify_password(req.current_password, row[0]):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")

    new_hash = hash_password(req.new_password)
    now_iso = datetime.now(timezone.utc).isoformat()
    con.execute(
        "UPDATE users SET password_hash = ?, token_version = COALESCE(token_version, 1) + 1 WHERE id = ?",
        (new_hash, user_id),
    )
    if current_user.get("session_id"):
        con.execute(
            "UPDATE user_sessions SET revoked = 1, revoked_at = ? WHERE user_id = ? AND session_id != ?",
            (now_iso, user_id, current_user["session_id"]),
        )
    con.commit()

    log_user_activity(user_id, "password_changed", "User updated password while authenticated")
    log_audit_event(user_id, current_user.get("full_name") or current_user["username"], current_user["role"], "PASSWORD_CHANGED", "Password rotated and prior tokens revoked", "User", user_id)

    return {
        "status": "success",
        "message": "Password changed successfully. Other active sessions have been signed out.",
    }


@router.post("/logout", summary="Logout and Invalidate Session")
async def logout(
    request: Request,
    response: Response,
    authorization: Optional[str] = Header(None),
    current_user: dict = Depends(get_current_user),
):
    """Revokes server-side session, clears HttpOnly cookie, and logs audit event."""
    raw_token = extract_token_from_request(request=request, authorization=authorization)
    revoke_session(session_id=current_user.get("session_id"), raw_token=raw_token)

    response.delete_cookie(key=settings.SESSION_COOKIE_NAME, path="/", httponly=True, samesite="lax")
    response.delete_cookie(key=settings.CSRF_COOKIE_NAME, path="/", samesite="lax")
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"

    log_user_activity(current_user["id"], "user_logout", f"User {current_user['username']} signed out.")
    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user.get("full_name") or current_user["username"],
        user_role=current_user["role"],
        action="USER_LOGOUT",
        details=f"Session invalidated on logout for '{current_user['username']}'.",
        entity_type="Auth",
        entity_id=current_user.get("session_id"),
        tenant_id=current_user.get("tenant_id") or "ten-community",
    )
    return {
        "status": "success",
        "message": "Successfully logged out.",
    }
