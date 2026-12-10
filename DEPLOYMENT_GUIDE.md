# AYUSHBridge 2.0 Production & Public Deployment Guide

## 1. Public HTTPS Deployment Architecture
AYUSHBridge 2.0 serves both the FastAPI API (`/api/v1/*`, `/fhir/*`) and the responsive web frontend (`/patient`, `/user`, `/admin`, `/login`, `/manifest.json`, `/sw.js`) from one unified server using **same-origin relative URLs (`''`)**—with zero dependency on `localhost` or `127.0.0.1` in production browsers.

### Ready-to-Deploy Platform Files Included
- **`Dockerfile`**: Single-container Python 3.11 production image running `uvicorn` on `${PORT:-8080}` with `--proxy-headers` and `/health/ready` healthcheck.
- **`render.yaml`**: One-click Render Web Service blueprint with a persistent 5 GB SSD volume mounted at `/var/data` (for SQLite WAL storage and persistent medical uploads/backups) plus auto-generated secrets.
- **`Procfile`**: Ready for Railway, Heroku, or Fly.io PaaS hosts.

---

## 2. Required & Optional Environment Variables (`.env`)
Copy `.env.example` to `.env` (or configure secrets in your hosting provider dashboard):

### Mandatory Security Variables
- **`AYUSH_ENV`**: Set to `production`
- **`AYUSH_SECRET_KEY`**: Cryptographically random JWT key (`>= 32` chars)
- **`AYUSH_ENCRYPTION_KEY`**: Persistent 32+ char AES-GCM vault key for medical text/document encryption
- **`PUBLIC_BASE_URL`**: Your public HTTPS URL (e.g., `https://ayushbridge.yourdomain.com`) — used for password reset links and metadata
- **`ALLOWED_ORIGINS`**: Explicit origin URLs (e.g., `https://ayushbridge.yourdomain.com`) — never `*`
- **`COOKIE_SECURE`**: `"true"` behind TLS reverse proxy (`Render`, `Cloud Run`, `Railway`, `Nginx`, `Caddy`)
- **`DEMO_MODE`**: `"false"` in production

### AI, Terminology & Database Integrations
- **`VISION_AI_ENABLED` / `VISION_AI_PROVIDER` / `VISION_AI_API_KEY` (or `GEMINI_API_KEY`)**: Enables the AI Skin & Rash Analyzer (`gemini`, `openai_compatible`, or `ollama_vision`). If unset, the endpoint transparently reports `configuration_required` instead of fabricating results.
- **`WHO_ICD11_CLIENT_ID` & `WHO_ICD11_CLIENT_SECRET`**: Optional live WHO ICD-11 API v2 OAuth credentials.
- **`MONGO_URI` / `MONGODB_URL`**: Optional MongoDB Atlas replica set mirroring URI.
- **`AYUSH_DB_PATH`**: Set to a persistent disk path (e.g. `/var/data/ayushbridge.db`) so deployments never lose SQLite records on container restart.

---

## 3. Deploying to Render / Railway / Cloud Run
1. Connect this Git repository (`main`) to Render (using `render.yaml`) or Railway (`Dockerfile` / `Procfile`).
2. Attach a persistent disk (`/var/data`) or object storage bucket for `data/uploads/` and SQLite before going live (never rely on ephemeral container filesystems for patient records).
3. Configure `PUBLIC_BASE_URL`, `ALLOWED_ORIGINS`, `AYUSH_SECRET_KEY`, `AYUSH_ENCRYPTION_KEY`, and `VISION_AI_API_KEY` (or `GEMINI_API_KEY`).
4. Verify live health after deploy:
   - `GET https://your-domain/health` -> `200 {"status": "healthy"}`
   - `GET https://your-domain/health/ready` -> `200 {"status": "ready", "production_config_issues": []}`

---

## 4. Scaling Beyond a Single Instance (PostgreSQL Migration Strategy)
SQLite WAL mode is reliable for local development and single-instance vertical scaling on persistent SSD storage (`--workers 1`). If horizontal multi-replica scaling is required:
1. Provision managed PostgreSQL (RDS / Cloud SQL / Neon / Supabase) and S3/GCS encrypted object storage for `data/uploads/`.
2. Export relational tables (`users`, `patients`, `consultations`, `skin_assessments`, `symptom_assessments`, `health_measurements`, `patient_allergies`, `patient_medications`, `patient_consents`, `appointments`, `health_reminders`, `doctor_summaries`, `patient_documents`, `audit_logs`) using `scripts/migrate_sqlite_to_postgres` or `pgloader` while retaining SQLite FTS5 read-only replica or migrating text search to PostgreSQL `tsvector` + `pg_trgm`.
3. Update upload storage helpers in `backend/services/document_reader.py` and `backend/services/skin_vision_service.py` to read/write signed S3/GCS keys instead of local disk paths.

---

## 5. Local Verification Commands
```powershell
.\.venv\Scripts\python.exe -m pytest tests\ -q
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8080 --workers 1
```
