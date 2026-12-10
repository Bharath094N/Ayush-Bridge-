# AYUSHBridge Automated Testing Report

**Execution Date:** 2026-12-10  
**Command:** `.\.venv\Scripts\python.exe -m pytest tests\ --cov=backend --cov-report=term-missing -q`  
**Isolated Test DB:** Temporary SQLite copy created per session in `tests/conftest.py` (`AYUSH_DB_PATH`).

## 1. Summary Metrics
- **Total Tests Executed:** 112
- **Passed:** 112 (100% of executed tests)
- **Failed:** 0
- **Skipped:** 0
- **Errors:** 0
- **Warnings:** 1 (`StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated`)
- **Backend Statement Coverage (`backend/`):** **73%** (`7735` statements, `2093` missed)
- **JavaScript Syntax Verification (`node --check`):** Passed with exit code 0 across `frontend/shared/api.js`, `frontend/js/api.js`, `frontend/sw.js`, `frontend/patient/body-map.js`, `frontend/patient/patient.js`, and `frontend/user/dashboard.js`.

## 2. Test Suites Covered

| Test File | Scope |
| :--- | :--- |
| `tests/test_api.py` | Terminology search, dual-coding, FHIR `Condition`, `$translate`, `ConceptMap` |
| `tests/test_ayushbridge_engine.py` | Transliteration, trigram similarity, confidence tiers, `ConceptMap` export |
| `tests/test_backend_package.py` | Canonical `backend` package & `app` compatibility shims |
| `tests/test_commercial_and_security.py` | Multi-tenant keys, RBAC, audit log integrity, PII masking |
| `tests/test_healthcare_platform.py` | Patient CRUD, consultations, FHIR Bundle export, HITL verifications, AI Lab |
| `tests/test_mandatory_auth.py` | Mandatory `/login` redirect, HttpOnly cookies, CSRF checks, unauthenticated blocks |
| `tests/test_master_engineering.py` | AES-256-GCM patient encryption, audit chain verification, FHIR validation |
| `tests/test_portals_and_security.py` | User & Admin portal APIs, Database Explorer safety, Local SLM/Ollama grounding |
| `tests/test_ai_assistant_and_portal_v2.py` | SSE streaming, session isolation, rate limiting, PII scrubbing, bookmarks |
| `tests/test_local_slm_and_documents.py` | Local SLM DB-only grounding, web enrichment PII scrubbing, PDF & image OCR upload |
| `tests/test_comprehensive_phases.py` | MongoDB sync outbox/retry/reconcile, DB backup/restore, `requires_revision` history, independent `fhir.resources.R4B` validation, WHO ICD-11 API v2 + offline fallback, patient search/archive |
| `tests/test_ayushbridge_2_0.py` | Patient self-registration & `/patient` routing, PWA manifest/SW/privacy/terms, Skin Analyzer emergency bypass (`112`), Pillow/NumPy photo quality gate, unconfigured Vision AI fallback (`configuration_required`), mocked Vision AI success & owner/doctor consent isolation, 14-region Body Map & symptom checker, multilingual (`hi`/`en`) structured health chat, lab biomarker parsing against printed ranges & radiology scan disclaimer, patient vitals/allergies/meds/reminders/appointments CRUD & JSON export |

## 3. Coverage Highlights by Module
- `backend/models/fhir.py`, `backend/models/terminology.py`, `backend/routers/ai_lab.py`, `backend/routers/analytics.py`: **100%**
- `backend/routers/verifications.py`: **95%**
- `backend/routers/search.py`: **94%**
- `backend/services/security.py`: **89%**
- `backend/database.py`, `backend/services/terminology_engine.py`, `backend/services/perf_monitor.py`: **88%**
- `backend/routers/condition.py`: **87%**
- `backend/services/local_slm_service.py`, `backend/services/report_analyzer_service.py`: **85%**
- `backend/services/dual_coding_service.py`: **84%**
- `backend/routers/ai_assistant.py`, `backend/routers/user.py`, `backend/config.py`: **83%**
- `backend/main.py`: **82%**
- `backend/routers/auth.py`, `backend/routers/patients.py`: **81%**

## 4. External Dependency & UI Verification Notes
- Live MongoDB Atlas (`MONGO_URI`), WHO ICD-11 OAuth2 (`WHO_ICD11_CLIENT_ID`/`SECRET`), and external Vision AI (`VISION_AI_API_KEY` / `GEMINI_API_KEY`) calls are mocked in offline/unconfigured pytest assertions so the suite verifies honest unavailability states without external network charges.
