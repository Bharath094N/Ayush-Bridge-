# AYUSHBridge Changelog

## [2.2.0] - 2026-12-10
### Added — AYUSHBridge 2.0 Patient Healthcare Companion & Cloud Deployment Readiness
- **Personal Patient Health Companion Portal (`/patient`, `backend/routers/patient_portal.py`, `frontend/patient/`):** Responsive mobile-first portal with collapsible drawer, mobile bottom quick-nav, and 11 views (*Home, My Health, AI Health Assistant, Skin & Rash Analyzer, Symptom Checker, Medical Reports, Health Records, Find a Doctor, Appointments, Profile, Settings*).
- **AI Skin & Rash Analyzer (`backend/services/skin_vision_service.py`):** Multi-photo upload & mobile camera capture (`capture="environment"`), immediate red-flag emergency triage (`112`), Pillow+NumPy photo lighting/sharpness gate, multimodal Vision AI routing (`VISION_AI_*` for Gemini, OpenAI-compatible, or Ollama Vision), honest `configuration_required`/`retake_requested` states, and authenticated owner/consented-clinician image serving.
- **Multilingual Health Assistant & Voice Support (`backend/services/patient_health_ai_service.py`):** Structured 6-part clinical education responses (`en`, `hi`, `te`, `ta`, `kn`, `ml`), Web Speech API dictation/readout, plus 14-region Front/Back Interactive SVG Body Map (`frontend/patient/body-map.js`).
- **Medical Report Analyzer (`backend/services/report_analyzer_service.py`):** Extracts lab biomarkers, compares values strictly against printed reference ranges (never inventing missing ranges), highlights radiology text-only limitations, and lists doctor questions.
- **Clinician Shared Intake (`frontend/user/`):** Added "Shared Patient Intake" view so doctors/AYUSH practitioners inspect patient-approved assessments and add clinician review notes without auto-confirming FHIR `Condition` resources.
- **PWA, Legal & Public Deployment Configs:** Removed hardcoded localhost runtime assumptions from `frontend/shared/api.js` and `frontend/js/api.js`, added `frontend/manifest.json`, static-only `frontend/sw.js`, `/privacy`, `/terms`, `GET /api/v1/public-config`, `Dockerfile`, `render.yaml`, `Procfile`, `.dockerignore`, and updated `DEPLOYMENT_GUIDE.md`.

## [2.1.0] - 2026-12-03
### Added
- **Local SLM AI Assistant (`backend/services/local_slm_service.py`):** Replaced external Gemini API calls with database-trained semantic + SQLite FTS5 Local SLM (`ayushbridge-db-slm-v1`) and optional local Ollama runtime support.
- **PII-Scrubbed Internet Enrichment (`backend/services/web_enrichment_service.py`):** Fetches supplemental reference summaries from Wikipedia Medical/Reference and Europe PMC with ABHA/phone/email redaction.
- **Patient PDF & Image OCR Reader (`backend/services/document_reader.py`):** Added multipart upload endpoints in Patient Management & AI Assistant using `pymupdf` + `Pillow` + `RapidOCR ONNX Runtime`, AES-256-GCM encrypted extracted text (`patient_documents`), and automatic NAMASTE/TM2 code detection.
- **Official WHO ICD-11 API v2 Client (`backend/services/who_icd11_service.py`):** Added OAuth2 client-credentials flow, `API-Version: v2` headers, caching, rate limiting, and SQLite offline fallback.
- **Independent FHIR Validation (`fhir.resources.R4B`):** Integrated R4B schema validation into `DualCodingService.validate_fhir_condition()` and added `Composition` as `entry[0]` in FHIR Document `Bundle` exports.
- **Reliable MongoDB Outbox & Reconciliation (`backend/database.py`):** Added `sync_outbox`, idempotent `replace_one(..., upsert=True)`, exponential backoff retries, `flush_sync_outbox()`, `reconcile_sqlite_to_mongodb()`, and `/api/v1/admin/mongodb/sync-status` + `/reconcile`.
- **Database Restore & Patient Archival (`healthcare_db.py`, `admin.py`, `patients.py`):** Added `POST /api/v1/admin/backup/restore` with integrity check & pre-restore safety snapshot, patient search `?q=`, consultation update, soft archival, and `requires_revision` + `mapping_verification_history`.
- **Production Readiness (`main.py`, `config.py`, `run_project.bat`):** Added structured request logging with `X-Request-ID`, global exception handler, `/health/ready`, `validate_production_config()`, and full dependency checks in `run_project.bat`.

### Fixed
- Persisted `AYUSH_ENCRYPTION_KEY` in `.env` and encrypted 5 existing plaintext `patients` rows and 57 `consultations.notes` rows at rest.
- Enabled `PRAGMA foreign_keys=ON` on SQLite connections, cleaned 56 pre-isolation test users, 38 duplicate test patients, and 36 orphan FK chat rows, and backfilled 12 curated target TM2 codes into `icd11_tm_concepts`.
- Omitted empty `telecom`, `address`, and `note` arrays in FHIR `Bundle` exports and normalized `ConceptMap` equivalence values to FHIR R4 (`relatedto`).
