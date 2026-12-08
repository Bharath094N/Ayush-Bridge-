# AYUSHBridge System Architecture

## 1. Architectural Overview

AYUSHBridge is a dual-portal, standards-aligned healthcare terminology interoperability platform connecting Indian traditional medicine (**NAMASTE**: Ayurveda, Siddha, Unani) with **WHO ICD-11 Chapter 26 (TM2)**, **WHO ICD-11 Biomedical (MMS)**, and **HL7 FHIR R4 / ABDM NRCES** profiles.

```mermaid
flowchart TD
    subgraph Portals ["Browser Portals (No Build Step)"]
        LOGIN["/login (frontend/login.html)"]
        USER["/user (frontend/user/*) - Clinicians & Researchers"]
        ADMIN["/admin (frontend/admin/*) - Administrators"]
    end

    subgraph Security ["Security & Middleware (backend/main.py, security.py)"]
        CSRF["CSRF Double-Submit + Origin + Security Headers + X-Request-ID"]
        AUTH["PBKDF2-HMAC-SHA256 (600k) + PyJWT HS256 + HttpOnly Cookie + Server Sessions"]
        RBAC["Role-Based Access Control (admin, terminology_expert, ayush_practitioner, doctor, researcher)"]
    end

    subgraph API ["FastAPI Application (/api/v1 & FHIR Root)"]
        SEARCH["/terminology (search, suggestions, who-icd11)"]
        COND["/condition (dual-code, batch, validate)"]
        FHIR["/ConceptMap/$translate, /ConceptMap/namaste-to-icd11tm2"]
        PAT["/patients (CRUD, search, archive, consultations, documents, FHIR Bundle)"]
        VER["/verifications (HITL queue, requires_revision, history)"]
        AI["/ai-assistant (Local SLM, PDF/Image OCR, Web Enrichment)"]
        ADM["/admin (KPIs, users, DB explorer, backup/restore, MongoDB sync)"]
    end

    subgraph Storage ["Persistence & External Integrations"]
        SQLITE[("SQLite + FTS5 (data/ayushbridge.db)\nAES-256-GCM Encrypted PHI")]
        UPLOADS["Encrypted Document Store (data/uploads/)"]
        MONGO[("MongoDB Atlas / Local + sync_outbox")]
        WHO["WHO ICD-11 API v2 (OAuth2 + Offline Fallback)"]
        WEB["Wikipedia / Europe PMC (PII-Scrubbed Enrichment)"]
    end

    Portals --> Security --> API
    API --> SQLITE
    AI --> UPLOADS
    AI --> WEB
    SEARCH --> WHO
    API --> MONGO
```

## 2. Core Modules

| Layer | File(s) | Responsibility |
| :--- | :--- | :--- |
| Entry Point | `backend/main.py` | FastAPI initialization, middleware, routing, SPA/auth redirects, `/health`, `/health/ready` |
| Config | `backend/config.py` | Environment loading (`.env`), secret resolution, production guard (`validate_production_config`) |
| Database | `backend/data/healthcare_db.py`, `backend/database.py` | Thread-local SQLite WAL pooling (`PRAGMA foreign_keys=ON`), migrations, backup/restore, MongoDB outbox sync & reconciliation |
| Privacy Vault | `backend/services/crypto_vault.py` | AES-256-GCM field encryption (`enc:v2:gcm:`), legacy v1 decryption, PII masking |
| Terminology | `backend/services/terminology_engine.py` | SQLite FTS5 BM25 + diacritic/phonetic transliteration + native script + trigram search across 7,358 NAMASTE codes & 1,403 mappings |
| Dual Coding & FHIR | `backend/services/dual_coding_service.py`, `backend/models/fhir.py` | `Condition`, `Parameters` (`$translate`), `ConceptMap`, and `fhir.resources.R4B` validation |
| WHO API | `backend/services/who_icd11_service.py` | OAuth2 `client_credentials` + `API-Version: v2` MMS search/validation with SQLite fallback |
| Local SLM & OCR | `backend/services/local_slm_service.py`, `backend/services/document_reader.py`, `backend/services/web_enrichment_service.py` | Database-trained semantic vector index + PyMuPDF/RapidOCR PDF/image reader + PII-scrubbed web enrichment |
