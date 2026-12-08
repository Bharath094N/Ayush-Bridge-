# AYUSHBridge Production Deployment Guide

## 1. Environment Configuration (`.env`)
Copy `.env.example` to `.env` and configure:
- **`AYUSH_ENV`**: Set to `production` for production deployments (`development` locally).
- **`AYUSH_SECRET_KEY`** & **`AYUSH_ENCRYPTION_KEY`**: Both **must** be random secrets `>= 32` characters (`python -c "import secrets; print(secrets.token_urlsafe(48))"`). Never deploy with ephemeral keys.
- **`DEMO_MODE`**: Must be `"false"` in production (disables `/api/v1/auth/demo-login`).
- **`COOKIE_SECURE`**: Set `"true"` behind HTTPS/TLS reverse proxies (`Nginx`, `Caddy`, `ALB`).
- **`ALLOWED_ORIGINS`**: Explicit comma-separated origin list (never `*` with credentials).
- **Optional Integrations:**
  - `MONGO_URI` / `MONGODB_URL`: MongoDB Atlas or self-hosted MongoDB replica set URI.
  - `WHO_ICD11_CLIENT_ID` & `WHO_ICD11_CLIENT_SECRET`: Official WHO ICD-11 API v2 credentials.
  - `LOCAL_SLM_PROVIDER`: `"db_slm"` (built-in) or `"ollama"` (`LOCAL_SLM_BASE_URL="http://127.0.0.1:11434"`).

## 2. Clean Installation & Verification
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```
*(Or with `uv`: `uv venv && uv pip install --python .venv\Scripts\python.exe -r requirements.txt`)*

Validate schema, dependencies, and readiness:
```powershell
.\.venv\Scripts\python.exe -c "from backend.data.healthcare_db import ensure_runtime_schema; ensure_runtime_schema()"
.\.venv\Scripts\python.exe -m pytest tests\ -q
```

## 3. Running in Production
Start behind a TLS-terminating reverse proxy (`Nginx` / `Caddy`) forwarding `X-Forwarded-Proto: https`:
```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8080 --workers 1
```
*(Note: Keep SQLite WAL mode on a single host with local SSD storage, or migrate primary relational storage to PostgreSQL before scaling horizontally across multiple nodes.)*

## 4. Health, Monitoring & Backup Operations
- **Liveness:** `GET /health` -> `200 {"status": "healthy", ...}`
- **Readiness & Config Check:** `GET /health/ready` -> reports `sqlite_ok`, `loaded_mappings`, `production_config_issues`
- **MongoDB Sync Telemetry:** `GET /api/v1/admin/mongodb/sync-status` & `POST /api/v1/admin/mongodb/reconcile`
- **Point-in-Time Backup & Restore:** `POST /api/v1/admin/backup/create` and `POST /api/v1/admin/backup/restore` (`confirm=true`)
