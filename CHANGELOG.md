# AYUSHBridge Changelog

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
