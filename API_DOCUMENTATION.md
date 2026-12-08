# AYUSHBridge REST & FHIR API Documentation

Interactive OpenAPI / Swagger UI is served at **`/docs`** and ReDoc at **`/redoc`**.  
All protected endpoints authenticate via `HttpOnly` session cookie (`ayush_session` + `X-CSRF-Token` on state-changing requests) or `Authorization: Bearer <token>`.

## 1. System & Health Endpoints
- `GET /health` — Public liveness status & loaded mapping count (`1403`).
- `GET /health/ready` — Readiness status (`sqlite_ok`, `total_namaste_codes`, `production_config_issues`).
- `GET /health/mongodb` — Admin-only MongoDB Atlas health & collection inspection.
- `GET /api/v1/stats` — System counts across Ayurveda, Siddha, and Unani.

## 2. Authentication (`/api/v1/auth`)
- `POST /api/v1/auth/login` — Email/username + password login (`remember_me` optional).
- `POST /api/v1/auth/register` — Self-service clinician/researcher registration (rejects `admin`/`terminology_expert`).
- `GET /api/v1/auth/me` — Active authenticated profile & CSRF cookie issuance.
- `POST /api/v1/auth/forgot-password` & `POST /api/v1/auth/reset-password` — Single-use SHA-256 token password reset.
- `POST /api/v1/auth/change-password` — Rotates password and increments `token_version`.
- `POST /api/v1/auth/logout` — Revokes server-side session & token digest and clears cookies.

## 3. Terminology, Dual-Coding & WHO ICD-11
- `GET /api/v1/terminology/search?q=&system=&limit=&threshold=` — Hybrid FTS5 + transliteration + native-script search.
- `GET /api/v1/terminology/suggestions?q=` — Autocomplete suggestions.
- `GET /api/v1/terminology/{code}` — Lookup single NAMASTE or TM2 concept.
- `GET /api/v1/terminology/who-icd11/status`, `/search?q=`, `/validate/{code}` — Official WHO ICD-11 API v2 integration with SQLite fallback.
- `POST /api/v1/condition/dual-code`, `POST /api/v1/condition/batch`, `POST /api/v1/condition/validate` — FHIR R4 `Condition` generation & `fhir.resources.R4B` validation.
- `GET` / `POST /ConceptMap/$translate` & `GET /ConceptMap/namaste-to-icd11tm2` — Standard HL7 FHIR R4 terminology translation endpoints.

## 4. Patients, Consultations & Uploaded Documents (`/api/v1/patients`)
- `GET /api/v1/patients?q=&include_archived=` — Tenant-isolated patient list & search.
- `POST /api/v1/patients`, `PUT /api/v1/patients/{id}`, `GET /api/v1/patients/{id}` — Encrypted PII patient CRUD.
- `POST /api/v1/patients/{id}/archive` & `DELETE /api/v1/patients/{id}?confirm=true` — Safe archival & admin-only deletion.
- `POST /api/v1/patients/{id}/consultations`, `PUT /api/v1/patients/{id}/consultations/{cns_id}` — Dual-coded consultations.
- `GET /api/v1/patients/{id}/fhir-bundle` — Complete HL7 FHIR R4 `Bundle` (`Composition` + `Patient` + `Organization` + `Condition`s + `Provenance`).
- `GET/POST /api/v1/patients/{id}/documents`, `/{doc_id}`, `/{doc_id}/file`, `DELETE` — Patient PDF & image upload with PyMuPDF + RapidOCR text extraction & encrypted storage.

## 5. Local SLM AI Assistant (`/api/v1/ai-assistant`)
- `GET /api/v1/ai-assistant/model-info` — Reports Local SLM (`ayushbridge-db-slm-v1`), OCR, and web enrichment status.
- `POST /api/v1/ai-assistant/upload-document`, `GET/DELETE /documents` — Attach PDF/image directly in AI chat.
- `POST /api/v1/ai-assistant/query` & `POST /api/v1/ai-assistant/stream` — Local database SLM + optional web enrichment + uploaded PDF/image reading.
- `GET/POST /sessions`, `PATCH /sessions/{id}`, `GET/DELETE /history/{id}`, `POST /feedback`.

## 6. Human-in-the-Loop Verifications & Admin (`/api/v1/verifications`, `/api/v1/admin`)
- `GET /api/v1/verifications`, `POST /{id}/review`, `PUT /{id}/edit`, `GET /{id}/history` — Supports `pending`, `under_review`, `requires_revision`, `approved`, `rejected`.
- `GET /api/v1/admin/dashboard`, `/users`, `/patients`, `/database/*`, `/backup`, `POST /backup/create`, `POST /backup/restore`, `GET /mongodb/sync-status`, `POST /mongodb/reconcile`.
