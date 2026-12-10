# AYUSHBridge 2.0: AI Personal Healthcare Companion & FHIR R4 NAMASTE–ICD-11 TM2 Platform

**AYUSHBridge** combines a **Personal Patient Healthcare Companion** (`/patient`) with a **Clinical Terminology & Dual-Coding Suite** (`/user`) and **Creator / Admin Governance Portal** (`/admin`) on **ONE unified FastAPI backend**, **ONE encrypted SQLite + FTS5 database**, and **ONE session/JWT security architecture**.

1. **Patient Health Companion (`/patient`)**: Mobile-first responsive companion featuring the **AI Skin & Rash Analyzer** (camera capture, red-flag `112` screening, Vision AI pipeline), **Interactive Body Map & Symptom Checker**, **Multilingual AI Health Assistant** (English + 5 Indian languages + Web Speech voice), **Medical Report Analyzer**, vitals charts, allergies/meds, reminders, Find a Doctor, appointments, consent controls, and JSON health export.
2. **Doctor & AYUSH Practitioner Portal (`/user`)**: NAMASTE (7,358 concepts) & WHO ICD-11 TM2 dual coding, FHIR R4 `Condition` & `$translate`, patient EHR, and **Shared Patient Intake** to review patient-consented assessments without auto-confirming AI guesses.
3. **Creator / Admin Portal (`/admin`)**: User administration, HITL mapping governance, database explorer, AI telemetry, MongoDB reconciliation, and backup/restore.

> **Deployment Note:** Uses same-origin relative API paths (`""`) with `Dockerfile`, `render.yaml`, `Procfile`, and `DEPLOYMENT_GUIDE.md` ready for public HTTPS cloud hosting.

---

## 🌟 Key Architecture & Portals

```mermaid
flowchart TD
    subgraph Client ["Client Interface (Zero External Cost)"]
        UP["User Portal (/ or /user)<br/>Practitioners & Clinicians"]
        AP["Creator / Admin Portal (/admin)<br/>Platform Administrators"]
    end

    subgraph Security ["Security & Auth Layer"]
        JWT["JWT Bearer Authentication<br/>PBKDF2-HMAC-SHA256 Salted Hashing"]
        RBAC["Role-Based Access Control (RBAC)<br/>require_roles(['admin']) Guard"]
    end

    subgraph Backend ["Unified FastAPI Backend (/api/v1)"]
        AuthRouter["Auth Router (/auth)"]
        UserRouter["User Portal Router (/user)"]
        AdminRouter["Admin Portal Router (/admin)"]
        SearchRouter["Terminology Engine (/search)"]
        DualCodeRouter["Dual-Coding & FHIR (/condition)"]
        AIRouter["AI Assistant (/ai-assistant)"]
        PatientsRouter["Patient EHR (/patients)"]
    end

    subgraph Data ["Data Storage & Indexing"]
        DB[("SQLite Database<br/>data/ayushbridge.db")]
        FTS[("SQLite FTS5<br/>Multilingual Full-Text Index")]
    end

    UP -->|JWT Token| Security
    AP -->|Admin JWT Token| Security
    Security --> Backend
    Backend --> DB
    Backend --> FTS
```

---

## 👥 Two Dedicated Portals

### 1. User Portal (`http://127.0.0.1:8080/` or `/user`)
Designed specifically for healthcare practitioners, medical officers, and researchers.
- **Authentication**: User registration, salted PBKDF2 login, forgot/reset password token flow, profile management.
- **User Dashboard**: Welcome banner, personalized live statistics (user's terminology searches, dual-coding operations, FHIR resources generated), quick-action cards, and recent activity log.
- **Terminology Search**: Fast sub-millisecond search across 7,358 NAMASTE morbidity codes (Ayurveda, Siddha, Unani) with multilingual support (English, Devanagari Sanskrit, Tamil, Arabic/Urdu) and ICD-11 TM2 concepts.
- **AI Clinical Assistant**:
  - Local database-trained Small Language Model (`ayushbridge-db-slm-v1`) grounded strictly in SQLite FTS5 & crosswalk records (zero Gemini API dependency, zero fabricated clinical codes).
  - Reads patient-uploaded PDFs and clinical images using PyMuPDF + RapidOCR ONNX Runtime with automatic NAMASTE / ICD-11 TM2 code detection.
  - Optional PII-scrubbed supplemental internet reference enrichment (Wikipedia Medical & Europe PMC).
  - Persistent multi-turn conversation threads saved to `ai_chat_logs` with strict user isolation.
- **Dual-Coding Workspace**: Crosswalk NAMASTE codes to WHO ICD-11 TM2 and biomedical ICD-11 MMS codes with confidence scores and clinical notes.
- **FHIR R4 Generator**: Produce NRCES-compliant HL7 FHIR R4 `Condition` resources with dual-coded terminology, 1-click JSON validation, copy, and download.
- **Patient Management**: Register patients, link ABHA IDs, record clinical consultations, and export ABDM-compliant FHIR Bundles.
- **Activity History**: Personal timeline of all terminology lookups, dual-coding records, and FHIR generations.

### 2. Creator / Admin Portal (`http://127.0.0.1:8080/admin`)
Designed for platform creators, super-admins, and governance teams with dark-navy executive styling. Guarded by strict backend RBAC (`require_roles(["admin"])`).
- **Admin Dashboard**: Live system KPI cards pulled directly from SQLite queries:
  - Total registered users & active accounts
  - Total patient records & clinical consultations
  - Total terminology records (7,358) & ICD-11 TM2 concepts (1,120)
  - Active mappings (1,403), verified mappings, and pending reviews
  - Total AI queries & platform activities
- **User Management**:
  - View full directory of registered users with registration dates and status.
  - Live search and filter by role (`practitioner`, `allopathic_doctor`, `terminology_expert`, `admin`, `researcher`).
  - 1-click activate / deactivate user accounts.
  - Role reassignment dropdown.
  - Secure: Passwords and salts are never exposed.
- **Database Explorer**:
  - Interactive table viewer for 9 core system tables (`users`, `patients`, `consultations`, `ayush_codes`, `icd11_tm_concepts`, `concept_mappings`, `mapping_verifications`, `ai_chat_logs`, `audit_logs`).
  - Search, pagination (25 records/page), record inspector modal with full JSON view.
  - 1-click CSV and JSON exports for clinical researchers.
  - Patient privacy protection: Sensitive patient PII masked for non-authorized viewers.
- **AI Monitoring Dashboard**:
  - Real-time AI telemetry: Total queries, successful retrievals, no-match rate, average response latency (ms).
  - Daily query volume trends and performance tracking.
  - Top asked clinical questions and most queried terminology concepts.
  - Audit-level AI Chat Log Inspector modal to review question, grounded response, retrieved concepts, status, latency, and session ID.
- **Mapping Governance**:
  - Human-in-the-loop review queue for terminology mappings.
  - One-click Approve or Reject with reviewer notes and immutable audit logging.
- **Analytics & Visualizations**:
  - Real-time bar distributions for AYUSH Systems (Ayurveda, Unani, Siddha).
  - Mapping Equivalence breakdown (Equivalent, Narrower, Broader, Related).
  - Verification Decision breakdown (Approved, Rejected, Pending).
  - User role distribution.
- **Dataset Management**:
  - Version inventory table tracking `NATIONAL_AYURVEDA_MORBIDITY_CODES`, `NATIONAL_SIDDHA_MORBIDITY_CODES`, `NATIONAL_UNANI_MORBIDITY_CODES`, and `WHO_ICD11_TM2` with record counts, ingest timestamps, and checksums.
- **Regulatory Audit Trail**:
  - Chronological, tamper-evident audit logs tracking all logins, updates, admin actions, and dual-coding generations.

---

## 📊 Ingested Database Statistics (`data/ayushbridge.db`)

| Dataset / Table | Ingested Records | Details |
| :--- | :--- | :--- |
| **Ayurveda Morbidity (`ayush_codes`)** | **2,910 codes** | National Ayurveda Morbidity codes with Devanagari and transliteration |
| **Siddha Morbidity (`ayush_codes`)** | **1,926 codes** | National Siddha Morbidity codes with Tamil script |
| **Unani Morbidity (`ayush_codes`)** | **2,522 codes** | National Unani Morbidity codes with Arabic/Urdu script |
| **WHO ICD-11 TM2 (`icd11_tm_concepts`)** | **1,132 concepts** | 1,120 WHO Chapter 26 concepts + 12 curated target concepts (`0` orphan targets) |
| **Concept Mappings (`concept_mappings`)** | **1,403 mappings** | Validated crosswalks between NAMASTE and ICD-11 TM2 |
| **Mapping Verifications (`mapping_verifications`)** | **23 records** | Expert-curated validation decisions |
| **Pre-seeded Users (`users`)** | **5 accounts** | Across all clinical and administrative roles |
| **Full-Text Search Engine** | **SQLite FTS5** | Sub-millisecond BM25 trigram search |

---

## 🚀 Getting Started

### Prerequisites
- Python 3.10+
- Modern Web Browser (Chrome, Firefox, Edge, Safari)
- Operating System: Windows, macOS, or Linux

### 1. Quick Launch (Windows)
Double-click `run_project.bat` or run:
```powershell
.\run_project.bat
```

### 2. Manual Launch
```powershell
# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# Start FastAPI server on port 8080
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8080 --reload
```

### 3. Portal URLs
- **User Portal**: [http://127.0.0.1:8080/](http://127.0.0.1:8080/) or [http://127.0.0.1:8080/user](http://127.0.0.1:8080/user)
- **Creator / Admin Portal**: [http://127.0.0.1:8080/admin](http://127.0.0.1:8080/admin)
- **Interactive Swagger REST API**: [http://127.0.0.1:8080/docs](http://127.0.0.1:8080/docs)
- **ReDoc Documentation**: [http://127.0.0.1:8080/redoc](http://127.0.0.1:8080/redoc)

---

## 🔑 Demonstration Accounts

All pre-seeded demo accounts use the standard password: `ayushbridge2026`

| Role | Email | Password | Access Level |
| :--- | :--- | :--- | :--- |
| **Hospital Administrator / Creator** | `admin@ayushbridge.org` | `ayushbridge2026` | **Full Admin & User Portals** |
| **AYUSH Practitioner (Ayurveda)** | `a.sharma@ayushbridge.org` | `ayushbridge2026` | User Portal (Practitioner) |
| **Allopathic / Integrated Doctor** | `r.mehta@ayushbridge.org` | `ayushbridge2026` | User Portal (Allopathic Doctor) |
| **Terminology Expert** | `k.swaminathan@ayushbridge.org` | `ayushbridge2026` | User Portal (Expert Reviewer) |
| **Clinical Researcher** | `e.rostova@ayushbridge.org` | `ayushbridge2026` | User Portal (Researcher) |

> **Security Note**: Ordinary practitioners attempting to access the Admin Portal or its APIs (`/api/v1/admin/*`) will receive a `403 Forbidden` response and an access-denied screen.

---

## 🧪 Automated Testing & Verification

The automated test suite includes **103 unit, API, security, database, FHIR R4B, WHO ICD-11, Local SLM, and E2E workflow tests** using an isolated temporary SQLite database (`tests/conftest.py`):

```powershell
# Run the complete test suite with coverage
.\.venv\Scripts\python.exe -m pytest tests\ --cov=backend --cov-report=term-missing -q
```

**Latest Verified Result: `103 passed, 1 warning in 32.00s` | `74%` backend statement coverage**

See full engineering reports in:
- [ARCHITECTURE.md](ARCHITECTURE.md)
- [DATABASE_DESIGN.md](DATABASE_DESIGN.md)
- [SECURITY.md](SECURITY.md)
- [TESTING_REPORT.md](TESTING_REPORT.md)
- [CLINICAL_VALIDATION_REPORT.md](CLINICAL_VALIDATION_REPORT.md)
- [FHIR_CONFORMANCE_REPORT.md](FHIR_CONFORMANCE_REPORT.md)
- [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md)
- [API_DOCUMENTATION.md](API_DOCUMENTATION.md)
- [CHANGELOG.md](CHANGELOG.md)
- [KNOWN_ISSUES.md](KNOWN_ISSUES.md)

---

## 📁 Project Directory Structure

```
AYUSHBridge/
├── backend/
│   ├── main.py                     # FastAPI application setup, static mounts, route handlers
│   ├── data/
│   │   ├── healthcare_db.py        # SQLite connection manager, schema initialization
│   │   ├── migrate_schema.py       # Safe schema migration script
│   │   └── link_app_proxy.py       # Backward-compatibility proxy for legacy test suite
│   ├── routers/
│   │   ├── auth.py                 # JWT login, registration, password reset, profile
│   │   ├── user.py                 # User portal dashboard stats & activity history
│   │   ├── admin.py                # Admin portal metrics, users, DB explorer, AI telemetry
│   │   ├── ai_assistant.py         # Grounded AI chatbot query & session management
│   │   ├── search.py               # FTS5 multilingual terminology search
│   │   ├── condition.py            # Dual-coding matrix & FHIR R4 Condition generator
│   │   └── patients.py             # Patient records, consultations & ABDM bundles
│   └── services/
│       ├── security.py             # Salted PBKDF2 hashing, JWT tokens, RBAC guards
│       ├── terminology_engine.py   # SQLite FTS5, exact & trigram matching
│       ├── dual_coding_service.py  # NAMASTE <-> ICD-11 TM2 crosswalk engine
│       └── fhir_service.py         # HL7 FHIR R4 NRCES Condition serializer
├── data/
│   ├── ayushbridge.db              # SQLite Database (7,358 codes, 1,120 TM2, 1,403 mappings)
│   └── ayushbridge.db.bak          # Safety database backup
├── frontend/
│   ├── shared/
│   │   ├── styles.css              # Shared healthcare typography, variables & animations
│   │   ├── api.js                  # Authenticated HTTP client with JWT interceptor
│   │   └── auth.js                 # Session management, token storage, portal access guards
│   ├── user/
│   │   ├── index.html              # Modern User Portal Dashboard (8 dedicated views)
│   │   ├── dashboard.js            # User portal view controller & search/coding logic
│   │   ├── chatbot.js              # Dedicated AI Clinical Assistant interface
│   │   └── styles.css              # User portal specific layout & chat bubble styles
│   └── admin/
│       ├── index.html              # Creator & Admin Portal (Dark/Navy governance layout)
│       ├── dashboard.js            # Admin portal workspace controller & metrics loader
│       ├── users.js                # Admin user directory management
│       ├── database.js             # Database table explorer & CSV/JSON exporter
│       ├── ai-monitor.js           # AI telemetry dashboards & chat log inspector
│       └── analytics.js            # System distribution & verification charts
├── tests/
│   ├── test_portals_and_security.py# 16 unit & integration tests for two portals & RBAC
│   ├── test_api.py                 # Core API endpoints tests
│   ├── test_ayushbridge_engine.py  # Terminology search & trigram engine tests
│   ├── test_backend_package.py     # Backend packaging & router tests
│   ├── test_commercial_and_security.py # Security & compliance tests
│   └── test_healthcare_platform.py # EHR & FHIR generator tests
├── run_project.bat                 # 1-click launch batch script
└── README.md                       # Comprehensive platform documentation
```

---

## ⚖️ Compliance & Standards

- **HL7 FHIR R4**: Adheres to the NRCES National Release for India and ABDM Health Information Exchange Guidelines.
- **WHO ICD-11 TM2**: Fully conforms to Chapter 26 Traditional Medicine Module 2 specifications.
- **Ayushman Bharat Digital Mission (ABDM)**: M3-level integration compliance with 14-digit ABHA validation and dual-coded FHIR resource generation.
- **Privacy & Security**: Passwords stored using PBKDF2-HMAC-SHA256 with individual cryptographic salts. Patient PII masked in administrative database explorer.

---

## 📜 License & Credits

Developed for the **Ministry of AYUSH** and academic clinical research in traditional Indian medicine informatics. Distributed under the **Apache 2.0 License**.
