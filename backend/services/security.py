"""
AYUSHBridge Cryptographic Security & Authentication Service
Provides:
- PBKDF2-HMAC-SHA256 Password Hashing (600,000 iterations + transparent legacy rehash)
- PyJWT HS256 Token Generation & Verification (iss/aud/sub/sid/tv claims)
- Persistent SQLite + Thread-Safe Brute-Force Rate Limiting
- Hash-Chained Immutable Audit Logging
- Multi-Tenancy Authentication & Role-Based Access Control (RBAC) Dependencies
"""

import hashlib
import hmac
import json
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional
import jwt
from fastapi import Header, HTTPException, Request, status, Depends
from backend.config import settings

PBKDF2_ITERATIONS = 600_000
LEGACY_PBKDF2_ITERATIONS = 100_000


# --- Password Hashing ---
def hash_password(plain_password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Generate versioned PBKDF2-HMAC-SHA256 password hash: pbkdf2_sha256$<iters>$<salt>$<hash>."""
    salt = secrets.token_bytes(16)
    pw_hash = hashlib.pbkdf2_hmac(
        "sha256",
        plain_password.encode("utf-8"),
        salt,
        iterations=iterations,
    )
    return f"pbkdf2_sha256${iterations}${salt.hex()}${pw_hash.hex()}"


def verify_password(plain_password: str, stored_hash: str) -> bool:
    """Constant-time verification of password against pbkdf2_sha256$... or legacy salt$hash."""
    try:
        if not stored_hash or "$" not in stored_hash or not plain_password:
            return False
        parts = stored_hash.split("$")
        if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
            iterations = int(parts[1])
            salt = bytes.fromhex(parts[2])
            expected_hash = bytes.fromhex(parts[3])
        elif len(parts) == 2:
            iterations = LEGACY_PBKDF2_ITERATIONS
            salt = bytes.fromhex(parts[0])
            expected_hash = bytes.fromhex(parts[1])
        else:
            return False

        actual_hash = hashlib.pbkdf2_hmac(
            "sha256",
            plain_password.encode("utf-8"),
            salt,
            iterations=iterations,
        )
        return hmac.compare_digest(expected_hash, actual_hash)
    except Exception:
        return False


def needs_password_rehash(stored_hash: str) -> bool:
    """Return True if stored_hash uses legacy 100k format or fewer than PBKDF2_ITERATIONS."""
    if not stored_hash or not stored_hash.startswith("pbkdf2_sha256$"):
        return True
    try:
        iters = int(stored_hash.split("$")[1])
        return iters < PBKDF2_ITERATIONS
    except Exception:
        return True


# --- Signed JWT Token System (PyJWT HS256) ---
def create_jwt_token(payload: Dict[str, Any], expires_in_seconds: Optional[int] = None) -> str:
    """Create a signed HS256 JWT token with standard claims."""
    now = int(time.time())
    ttl = expires_in_seconds or (settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60)
    claims = {
        **payload,
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": now,
        "exp": now + ttl,
        "jti": secrets.token_hex(12),
    }
    return jwt.encode(claims, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_jwt_token(token: str) -> Dict[str, Any]:
    """Validate JWT token signature, issuer, audience, and expiration using PyJWT."""
    try:
        return jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            audience=settings.JWT_AUDIENCE,
            issuer=settings.JWT_ISSUER,
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token signature verification failed or claims invalid.",
            headers={"WWW-Authenticate": "Bearer"},
        )


# --- API Key Generator & Validator ---
def generate_api_key(tenant_id: str) -> tuple[str, str, str]:
    """Generate a production API key: (raw_key, key_prefix, key_hash)."""
    random_part = secrets.token_hex(20)
    raw_key = f"ayush_live_{random_part}"
    prefix = f"ayush_live_{random_part[:6]}..."
    key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    return raw_key, prefix, key_hash


def hash_api_key(raw_key: str) -> str:
    """Hash raw API key using SHA-256 for secure database comparison."""
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


# --- Brute-Force Login Rate Limiter (In-Memory + SQLite Persistent) ---
_login_failures: Dict[str, List[float]] = {}
_login_rate_lock = threading.Lock()
_schema_initialized = False
_schema_lock = threading.Lock()


def ensure_session_tables() -> None:
    """Ensure session, revocation, rate limit, and index tables exist non-destructively."""
    global _schema_initialized
    from backend.data.healthcare_db import ensure_runtime_schema
    with _schema_lock:
        ensure_runtime_schema()
        _schema_initialized = True


def _load_rate_attempts(rate_key: str, cutoff: float) -> List[float]:
    mem = [ts for ts in _login_failures.get(rate_key, []) if ts > cutoff]
    if mem:
        return mem
    try:
        from backend.data.healthcare_db import get_db_connection
        con = get_db_connection()
        row = con.execute("SELECT failures_json FROM rate_limits WHERE rate_key = ?", (rate_key,)).fetchone()
        if row and row[0]:
            db_attempts = [float(ts) for ts in json.loads(row[0]) if float(ts) > cutoff]
            _login_failures[rate_key] = db_attempts
            return db_attempts
    except Exception:
        pass
    return []


def _persist_rate_attempts(rate_key: str, attempts: List[float], now: float) -> None:
    try:
        from backend.data.healthcare_db import get_db_connection
        con = get_db_connection()
        if not attempts:
            con.execute("DELETE FROM rate_limits WHERE rate_key = ?", (rate_key,))
        else:
            con.execute(
                """
                INSERT INTO rate_limits (rate_key, failures_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(rate_key) DO UPDATE SET failures_json = excluded.failures_json, updated_at = excluded.updated_at
                """,
                (rate_key, json.dumps(attempts), now),
            )
        con.commit()
    except Exception:
        pass


def check_login_rate_limit(rate_key: str) -> Optional[int]:
    """Return retry-after seconds if failed attempts threshold exceeded, else None."""
    now = time.time()
    window = max(10, settings.LOGIN_RATE_WINDOW_SECONDS)
    max_attempts = max(3, settings.LOGIN_MAX_ATTEMPTS)
    cutoff = now - window
    with _login_rate_lock:
        attempts = _load_rate_attempts(rate_key, cutoff)
        _login_failures[rate_key] = attempts
        if len(attempts) >= max_attempts:
            oldest = min(attempts)
            return max(1, int(window - (now - oldest)))
    return None


def record_login_failure(rate_key: str) -> None:
    """Record a failed attempt timestamp in memory and SQLite for brute-force protection."""
    now = time.time()
    window = max(10, settings.LOGIN_RATE_WINDOW_SECONDS)
    cutoff = now - window
    with _login_rate_lock:
        attempts = _load_rate_attempts(rate_key, cutoff)
        attempts.append(now)
        _login_failures[rate_key] = attempts
        _persist_rate_attempts(rate_key, attempts, now)


def clear_login_failures(rate_key: str) -> None:
    """Reset failed attempts after successful authentication."""
    with _login_rate_lock:
        _login_failures.pop(rate_key, None)
        _persist_rate_attempts(rate_key, [], time.time())


def reset_all_login_rate_limits() -> None:
    """Clear both in-memory and SQLite failure tracking (used in automated tests)."""
    with _login_rate_lock:
        _login_failures.clear()
        try:
            from backend.data.healthcare_db import get_db_connection
            con = get_db_connection()
            con.execute("DELETE FROM rate_limits")
            con.commit()
        except Exception:
            pass


def create_user_session(
    user_id: str,
    role: str,
    tenant_id: str = "ten-community",
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    expires_in_seconds: Optional[int] = None,
) -> tuple[str, int, str]:
    """Persist a server-side session record and return (session_id, ttl_seconds, expires_at_iso)."""
    ensure_session_tables()
    from backend.data.healthcare_db import get_db_connection

    ttl_seconds = expires_in_seconds or (settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60)
    now_dt = datetime.now(timezone.utc)
    exp_dt = now_dt + timedelta(seconds=ttl_seconds)
    now_iso = now_dt.isoformat()
    exp_iso = exp_dt.isoformat()
    session_id = f"sid-{secrets.token_hex(16)}"

    con = get_db_connection()
    con.execute(
        """
        INSERT INTO user_sessions
        (session_id, user_id, role, tenant_id, ip_address, user_agent, created_at, last_seen_at, expires_at, revoked)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            session_id,
            user_id,
            role,
            tenant_id or "ten-community",
            (ip_address or "")[:120],
            (user_agent or "")[:250],
            now_iso,
            now_iso,
            exp_iso,
        ),
    )
    con.commit()
    return session_id, ttl_seconds, exp_iso


def revoke_session(session_id: Optional[str] = None, raw_token: Optional[str] = None) -> None:
    """Revoke server-side session and/or standalone bearer token digest."""
    ensure_session_tables()
    from backend.data.healthcare_db import get_db_connection

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    exp_iso = (now_dt + timedelta(minutes=settings.REMEMBER_TOKEN_EXPIRE_MINUTES)).isoformat()

    con = get_db_connection()
    if session_id:
        con.execute(
            "UPDATE user_sessions SET revoked = 1, revoked_at = ? WHERE session_id = ?",
            (now_iso, session_id),
        )
    if raw_token:
        tok_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        con.execute(
            "INSERT OR IGNORE INTO revoked_tokens (token_hash, revoked_at, expires_at) VALUES (?, ?, ?)",
            (tok_hash, now_iso, exp_iso),
        )
    con.commit()


def extract_token_from_request(
    request: Optional[Request] = None,
    authorization: Optional[str] = None,
) -> Optional[str]:
    """Extract session JWT from Authorization Bearer header or HttpOnly session cookie."""
    if authorization and isinstance(authorization, str) and authorization.startswith("Bearer "):
        tok = authorization[7:].strip()
        if tok:
            return tok
    if request is not None:
        cookie_tok = request.cookies.get(settings.SESSION_COOKIE_NAME)
        if cookie_tok:
            return cookie_tok.strip()
    return None


def authenticate_token(token: str) -> Dict[str, Any]:
    """Validate JWT signature, revocation, server session, token_version, and active user record."""
    payload = decode_jwt_token(token)
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token does not contain user identifier",
            headers={"WWW-Authenticate": "Bearer"},
        )

    ensure_session_tables()
    from backend.data.healthcare_db import get_db_connection

    tok_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    sid = payload.get("sid")
    token_ver_claim = payload.get("tv")
    now_dt = datetime.now(timezone.utc)

    con = get_db_connection()
    cur = con.cursor()
    if cur.execute("SELECT 1 FROM revoked_tokens WHERE token_hash = ?", (tok_hash,)).fetchone():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been invalidated. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    session_expires_at: Optional[str] = None
    if sid:
        s_row = cur.execute(
            "SELECT user_id, expires_at, revoked FROM user_sessions WHERE session_id = ?",
            (sid,),
        ).fetchone()
        if not s_row or s_row[0] != user_id or int(s_row[2]) == 1:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session expired or logged out. Please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            exp_dt = datetime.fromisoformat(s_row[1])
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        except Exception:
            exp_dt = now_dt - timedelta(seconds=1)
        if exp_dt <= now_dt:
            cur.execute(
                "UPDATE user_sessions SET revoked = 1, revoked_at = ? WHERE session_id = ?",
                (now_dt.isoformat(), sid),
            )
            con.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session expired. Please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        session_expires_at = s_row[1]
        cur.execute(
            "UPDATE user_sessions SET last_seen_at = ? WHERE session_id = ?",
            (now_dt.isoformat(), sid),
        )
        con.commit()

    row = cur.execute(
        """
        SELECT u.id, u.username, u.email, u.full_name, u.role, u.hospital_name,
               u.registration_id, u.tenant_id, t.name, t.tier, t.status,
               COALESCE(u.token_version, 1)
        FROM users u
        LEFT JOIN tenants t ON u.tenant_id = t.id
        WHERE u.id = ? AND u.is_active = 1
        """,
        (user_id,),
    ).fetchone()

    if not row:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account no longer active or valid",
            headers={"WWW-Authenticate": "Bearer"},
        )

    current_tv = int(row[11] or 1)
    if token_ver_claim is not None and int(token_ver_claim) != current_tv:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credentials changed; previous session invalidated. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return {
        "id": row[0],
        "username": row[1],
        "email": row[2],
        "full_name": row[3],
        "role": row[4],
        "hospital_name": row[5],
        "registration_id": row[6],
        "tenant_id": row[7],
        "tenant_name": row[8],
        "tenant_tier": row[9],
        "tenant_status": row[10],
        "token_version": current_tv,
        "session_id": sid,
        "session_expires_at": session_expires_at,
    }


def get_authenticated_user_from_request(request: Request) -> Optional[Dict[str, Any]]:
    """Synchronously authenticate browser page requests from HttpOnly session cookie or Bearer header."""
    token = extract_token_from_request(
        request=request,
        authorization=request.headers.get("Authorization"),
    )
    if not token:
        return None
    try:
        return authenticate_token(token)
    except HTTPException:
        return None


# --- FastAPI Dependency Guards ---
async def get_current_user(
    request: Request,
    authorization: Optional[str] = Header(None),
) -> Dict[str, Any]:
    """Extract and authenticate the user from Bearer header or HttpOnly session cookie."""
    token = extract_token_from_request(request=request, authorization=authorization)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return authenticate_token(token)


def require_roles(allowed_roles: List[str]):
    """Role-based access guard dependency factory."""
    async def role_checker(current_user: Dict[str, Any] = Depends(get_current_user)):
        user_role = current_user.get("role")
        if user_role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied. Requires one of roles: {', '.join(allowed_roles)}. Your role is '{user_role}'."
            )
        return current_user
    return role_checker


require_admin = require_roles(["admin"])


async def get_optional_current_user(
    request: Request,
    authorization: Optional[str] = Header(None),
) -> Optional[Dict[str, Any]]:
    """Extract current user if valid Bearer header or session cookie is present, else None."""
    token = extract_token_from_request(request=request, authorization=authorization)
    if not token:
        return None
    try:
        return authenticate_token(token)
    except Exception:
        return None


def _compute_audit_entry_hash(
    prev_hash: str,
    tenant_id: str,
    timestamp: str,
    user_id: str,
    action: str,
    details: str,
    entity_type: str,
    entity_id: Optional[str],
) -> str:
    payload = "|".join([
        prev_hash or "GENESIS",
        tenant_id or "",
        timestamp or "",
        user_id or "",
        action or "",
        details or "",
        entity_type or "",
        entity_id or "",
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def log_audit_event(
    user_id: str,
    user_name: str,
    user_role: str,
    action: str,
    details: str,
    entity_type: str,
    entity_id: Optional[str] = None,
    tenant_id: str = "ten-community"
):
    """Append tamper-evident hash-chained immutable audit log entry."""
    try:
        from backend.data.healthcare_db import get_db_connection
        ensure_session_tables()
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        con = get_db_connection()
        cur = con.cursor()
        prev_row = cur.execute(
            "SELECT entry_hash FROM audit_logs WHERE entry_hash IS NOT NULL AND entry_hash != '' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        prev_hash = prev_row[0] if prev_row else "GENESIS"
        entry_hash = _compute_audit_entry_hash(
            prev_hash, tenant_id, now_iso, user_id, action, details, entity_type, entity_id
        )
        cur.execute("""
            INSERT INTO audit_logs (tenant_id, timestamp, user_id, user_name, user_role, action, details, entity_type, entity_id, prev_hash, entry_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (tenant_id, now_iso, user_id, user_name, user_role, action, details, entity_type, entity_id, prev_hash, entry_hash))
        audit_row_id = cur.lastrowid
        con.commit()

        from backend.database import DATABASE_NAME, mirror_document_to_atlas
        mirror_document_to_atlas("auditlogs", {
            "id": audit_row_id,
            "tenant_id": tenant_id,
            "timestamp": now_iso,
            "user_id": user_id,
            "user_name": user_name,
            "user_role": user_role,
            "action": action,
            "details": details,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
        }, db_name=DATABASE_NAME)
    except Exception as e:
        print(f"[Security Log] Failed to write audit event: {e}")


def verify_audit_chain() -> Dict[str, Any]:
    """Verify integrity of hash-chained audit_logs entries."""
    from backend.data.healthcare_db import get_db_connection
    con = get_db_connection()
    rows = con.execute("""
        SELECT id, tenant_id, timestamp, user_id, action, details, entity_type, entity_id,
               COALESCE(prev_hash, ''), COALESCE(entry_hash, '')
        FROM audit_logs ORDER BY id ASC
    """).fetchall()
    chained_count = 0
    legacy_count = 0
    broken_ids: List[int] = []
    expected_prev = "GENESIS"
    for r in rows:
        row_id, t_id, ts, u_id, act, det, e_type, e_id, p_hash, e_hash = r
        if not e_hash:
            legacy_count += 1
            continue
        chained_count += 1
        recomputed = _compute_audit_entry_hash(p_hash, t_id, ts, u_id, act, det, e_type, e_id)
        if p_hash != expected_prev or not hmac.compare_digest(recomputed, e_hash):
            broken_ids.append(row_id)
        expected_prev = e_hash
    return {
        "valid": len(broken_ids) == 0,
        "total_entries": len(rows),
        "chained_entries": chained_count,
        "legacy_unchained_entries": legacy_count,
        "broken_ids": broken_ids,
    }


def log_user_activity(user_id: str, activity_type: str, details: str):
    """Log user activity for user history and dashboard analytics."""
    try:
        from backend.data.healthcare_db import get_db_connection
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        con = get_db_connection()
        con.execute("""
            INSERT INTO user_activity_logs (user_id, activity_type, details, created_at)
            VALUES (?, ?, ?, ?)
        """, (user_id, activity_type, details, now_iso))
        con.commit()
    except Exception as e:
        print(f"[Security Log] Failed to write user activity: {e}")
