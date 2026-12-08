# AYUSHBridge – Complete Setup & Quickstart Guide

Welcome to **AYUSHBridge: A FHIR R4–Based Smart Terminology Mapping and Dual-Coding Platform for NAMASTE–ICD-11 TM2 in Electronic Health Records**.

This guide provides end-to-end instructions for installing, configuring, running, and testing the AYUSHBridge application on any local machine (Windows, macOS, or Linux).

---

## 📋 1. System Requirements & Prerequisites

- **Operating System:** Windows 10/11, macOS (Intel/Apple Silicon), or Linux (Ubuntu, Debian, Fedora, Arch, etc.)
- **Python Version:** Python **3.10**, **3.11**, or **3.12+** installed
- **Disk Space:** ~50 MB (excluding virtual environment)
- **External Dependencies:** **None** (100% Free-Tier local stack; no paid cloud APIs, no external database servers, no Docker required)
- **Database:** Bundled SQLite database with Full-Text Search (FTS5) pre-seeded at `data/ayushbridge.db` (5.3 MB)

---

## ⚙️ 2. Step-by-Step Setup Instructions

### Step 2.1: Extract the Project
Extract the zip file to your preferred folder:
```bash
# Example folder location:
cd "AYUSHBridge_Project"
```

### Step 2.2: Create and Activate a Python Virtual Environment

#### On Windows (PowerShell):
```powershell
# Create virtual environment
python -m venv .venv

# Activate virtual environment
.\.venv\Scripts\Activate.ps1
```
*(If you see an execution policy error in PowerShell, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` first).*

#### On Windows (Command Prompt / cmd.exe):
```cmd
python -m venv .venv
.\.venv\Scripts\activate.bat
```

#### On macOS & Linux (bash/zsh):
```bash
python3 -m venv .venv
source .venv/bin/activate
```

---

### Step 2.3: Install Dependencies
With the virtual environment activated, install the required packages:

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

The dependencies in `requirements.txt`:
- `fastapi` — Asynchronous high-performance web framework
- `uvicorn` — ASGI production web server
- `pydantic` — Data validation and FHIR model serialization
- `httpx` — Async HTTP client for test suite and API integration
- `pytest` — Automated testing framework
- `xlrd` — Ingestion utility for legacy Morbidity Excel sheets

---

## 🚀 3. Running the Application

### Launch the Server:
```bash
# Windows / macOS / Linux (from project root):
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload
```

*(Note: If port `8080` is in use on your machine, simply change it to `--port 8000` or `--port 5000`.)*

### Access Live URLs in Your Web Browser:
| Interface | URL | Description |
| :--- | :--- | :--- |
| **Main Web Application** | **[http://127.0.0.1:8080](http://127.0.0.1:8080)** | Complete Healthcare SaaS UI (Landing page, 12 clinical modules, live search, dual-coding) |
| **Interactive Swagger API** | **[http://127.0.0.1:8080/docs](http://127.0.0.1:8080/docs)** | OpenAPI 3.0 interactive testing console for all endpoints |
| **ReDoc Documentation** | **[http://127.0.0.1:8080/redoc](http://127.0.0.1:8080/redoc)** | Clean technical REST API documentation |
| **FHIR R4 ConceptMap** | **[http://127.0.0.1:8080/ConceptMap/namaste-to-icd11tm2](http://127.0.0.1:8080/ConceptMap/namaste-to-icd11tm2)** | Live HL7 FHIR R4 ConceptMap resource |

---

## 🧪 4. Running the Automated Test Suite

AYUSHBridge comes with a comprehensive test suite with 27 test cases validating search, dual-coding, FHIR compliance, RBAC, and AI evaluation metrics.

```bash
# On Windows (PowerShell):
$env:PYTHONPATH="."
pytest tests/ -v

# On Windows (CMD):
set PYTHONPATH=.
pytest tests/ -v

# On macOS / Linux:
PYTHONPATH=. pytest tests/ -v
```

Expected output:
```text
============================= 27 passed in ~2.5s ==============================
```

---

## 👥 5. Demonstration User Accounts & Roles

The application comes with 5 pre-configured demonstration personas. You can sign in using **1-Click Demo Badges** on the login screen or using the credentials below:

| Persona | Role | Default Email | Default Password | Special Privileges |
| :--- | :--- | :--- | :--- | :--- |
| **Dr. Amit Sharma** | `ayush_practitioner` | `a.sharma@ayushbridge.org` | `ayushbridge2026` | Clinical Search, Dual-Coding, Patient EHR |
| **Dr. Rajesh Mehta** | `doctor` (Allopathic) | `r.mehta@apollo.org` | `ayushbridge2026` | Integrated EHR, Dual-Coding, Crosswalks |
| **Prof. K. Swaminathan** | `terminology_expert` | `k.swaminathan@nis.org` | `ayushbridge2026` | Human-in-the-Loop Mapping Verification (Approve/Reject) |
| **Priya Desai** | `administrator` | `p.desai@ayush.gov.in` | `ayushbridge2026` | User Administration, Regulatory Audit Trail |
| **Dr. Elena Rostova** | `researcher` | `e.rostova@who.int` | `ayushbridge2026` | AI Evaluation Lab, Analytics, Export Tools |

*(You can also register a new user on the registration page; new registrations automatically get authenticated into their selected role).*

---

## 📁 6. Codebase Directory Structure

```text
AYUSHBridge_Project/
├── app/                              # Core Backend Application
│   ├── main.py                       # FastAPI root application, CORS, and SPA static mount
│   ├── config.py                     # System URIs (NAMASTE, ICD-11 TM2, NRCES Condition)
│   ├── data/
│   │   ├── healthcare_db.py          # SQLite FTS5 schema creation & seed data loader
│   │   ├── ingest.py                 # Morbidity ingestion pipeline
│   │   └── seed_terminologies.py     # Initial terminology bootstrapping
│   ├── models/
│   │   ├── fhir.py                   # Pydantic models for FHIR R4 Condition & ConceptMap
│   │   └── terminology.py            # Terminology records and match candidate schemas
│   ├── routers/
│   │   ├── ai_assistant.py           # Grounded clinical chatbot API (/api/v1/ai-assistant)
│   │   ├── ai_lab.py                 # Academic AI Evaluation Lab API (/api/v1/ai-lab)
│   │   ├── analytics.py              # KPIs, audit logs & CSV exports (/api/v1/analytics)
│   │   ├── auth.py                   # Role-based authentication & users (/api/v1/auth)
│   │   ├── condition.py              # FHIR dual-coded Condition endpoint
│   │   ├── fhir_terminology.py       # FHIR $translate and ConceptMap endpoints
│   │   ├── patients.py               # Patient EHR & ABDM Bundle export (/api/v1/patients)
│   │   ├── search.py                 # FTS5 terminology search router (/api/v1/search)
│   │   └── verifications.py          # Governance & verification queue (/api/v1/verifications)
│   └── services/
│       ├── dual_coding_service.py    # Non-overwriting FHIR Condition & ConceptMap builder
│       └── terminology_engine.py     # Multi-stage hybrid search & alignment engine
├── data/                             # Pre-seeded Data Assets & Raw Data Sources
│   ├── ayushbridge.db                # SQLite 3 database with FTS5 virtual tables (5.3 MB)
│   ├── namaste_tm2_mapped.csv        # 789 colleague-curated Ayurveda-to-TM2 mappings
│   ├── tm2_concepts.csv              # 1,120 WHO ICD-11 Traditional Medicine concepts
│   ├── NATIONAL_AYURVEDA_MORBIDITY_CODES.xls # 2,910 Ayurveda Morbidity codes
│   ├── NATIONAL_SIDDHA_MORBIDITY_CODES.xls   # 1,926 Siddha Morbidity codes
│   └── NATIONAL_UNANI_MORBIDITY_CODES.xls    # 2,522 Unani Morbidity codes
├── frontend/
│   └── index.html                    # Single-Page Application (Landing Page + 12 Modules)
├── tests/                            # Automated Pytest Suite (27 test cases)
│   ├── test_api.py                   # Core API, FHIR translate & Condition tests
│   ├── test_ayushbridge_engine.py    # Search engine, scripts, & ConceptMap tests
│   └── test_healthcare_platform.py   # RBAC, patients, verifications, & AI Lab tests
├── README.md                         # Project documentation and architectural overview
├── requirements.txt                  # Python dependencies
└── SETUP_GUIDE.md                    # This step-by-step setup guide
```

---

## ❓ 7. Frequently Asked Questions & Troubleshooting

### Q1: Do I need to set up MySQL, PostgreSQL, or MongoDB?
**No.** AYUSHBridge uses an embedded SQLite 3 engine with FTS5 enabled, located at `data/ayushbridge.db`. It runs self-contained without needing any database servers or background services.

### Q2: How can I re-seed or reset the database?
If you ever want to re-seed the database to fresh factory state, run:
```bash
python -m app.data.healthcare_db
```
This re-creates all tables (`users`, `patients`, `consultations`, `mapping_verifications`, `audit_logs`) and re-indexes all 7,358 NAMASTE morbidity codes.

### Q3: What if port 8080 is already occupied?
If another application is using port 8080:
```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Then visit `http://127.0.0.1:8000`.

### Q4: Does this require an internet connection?
The backend runs 100% offline. The frontend loads the Inter font and Tailwind CSS from standard CDNs. If running in a completely air-gapped environment without internet access, standard system fallback fonts and styles render automatically.

---

*Developed for the Ayushman Bharat Digital Mission (ABDM) and WHO Traditional Medicine ICD-11 TM2 Interoperability.*
