# AYUSHBridge Security Architecture

## 1. Authentication & Session Security
- **Password Hashing:** `PBKDF2-HMAC-SHA256` with `600,000` iterations and 16-byte cryptographic random salts (`pbkdf2_sha256$<iters>$<salt>$<hash>`), supporting backward-compatible verification and automatic rehash of legacy `100,000`-iteration hashes (`backend/services/security.py`).
- **JWT Tokens:** Signed `HS256` tokens via `PyJWT` enforcing `iss` (`ayushbridge`), `aud` (`ayushbridge-api`), `sub`, `exp`, `iat`, `jti`, `sid` (server-side session ID), and `tv` (`token_version`).
- **Cookie Security:** Browser sessions use `HttpOnly`, `SameSite=Lax` cookies (`ayush_session`), with `Secure=True` automatically enabled under HTTPS (`COOKIE_SECURE=true` or `x-forwarded-proto=https`). Sensitive tokens are never stored in `localStorage` or `sessionStorage`.
- **CSRF Protection:** Double-submit cookie (`ayush_csrf` + `X-CSRF-Token` header) plus `Sec-Fetch-Site` cross-site blocking and `Origin`/`Host` validation on cookie-authenticated `POST`/`PUT`/`PATCH`/`DELETE` requests.
- **Session Revocation:** `POST /api/v1/auth/logout`, password changes, and password resets revoke server-side rows in `user_sessions`, record token digests in `revoked_tokens`, and increment `users.token_version`.
- **Rate Limiting:** Persistent SQLite + in-memory sliding-window throttling on login, forgot-password, password-reset, and AI queries.

## 2. Role-Based Access Control (RBAC) & Tenant Isolation
- Roles: `admin`, `terminology_expert`, `ayush_practitioner`, `doctor`, `researcher`.
- Self-registration rejects privileged roles (`admin`, `administrator`, `terminology_expert`, `system_admin`) with `403 Forbidden`.
- Administrative APIs (`/api/v1/admin/*`, `/health/mongodb`, `/download/codebase.zip`) enforce `require_roles(["admin"])`.
- Patient records, consultations, and uploaded PDF/image documents enforce tenant isolation (`tenant_id`), blocking cross-clinic access with `403 Forbidden`.

## 3. Patient Data Protection & Auditability
- **Encryption at Rest:** Patient `abha_id`, `contact`, `address`, consultation `notes`, and uploaded document OCR text (`extracted_text_enc`) are encrypted using **AES-256-GCM** (`enc:v2:gcm:<nonce+ciphertext>`) via `AYUSH_ENCRYPTION_KEY`.
- **Admin PII Masking & Safe Exports:** Administrative dashboards & CSV exports mask ABHA IDs (`mask_sensitive_pii`) and strip `password_hash`, `user_sessions`, `revoked_tokens`, and `api_keys` from Database Explorer.
- **Immutable Audit Trail:** `audit_logs` records SHA-256 hash chains (`prev_hash` -> `entry_hash`) verifiable via `verify_audit_chain()`.
- **External Privacy Guardrails:** Web enrichment strips ABHA IDs, phone numbers, and emails before calling public APIs; WHO ICD-11 credentials and MongoDB URIs are masked/never returned to frontend clients.

## 4. Known Regulatory Scope Notice
- Technical security controls (PBKDF2, AES-256-GCM, RBAC, audit chaining, PII masking) are implemented and tested; formal compliance certification under India's **Digital Personal Data Protection (DPDP) Act** and **ABDM** requires organizational DPIA, consent governance, and accredited third-party security/compliance assessment.
