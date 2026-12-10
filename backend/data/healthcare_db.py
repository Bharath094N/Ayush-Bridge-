"""
AYUSHBridge Extended Healthcare Database Schema & Multi-Tenancy Seeder
Adds:
- Tenants (Multi-Tenancy isolation: AIIA Delhi, Apollo Wellness, NIS Chennai, ABDM Community Sandbox)
- API Keys (SaaS API Key generation, quota limits & usage metering)
- Users (Role-based access with PBKDF2-HMAC-SHA256 password security)
- Patients (Synthetic ABDM ABHA records with tenant isolation)
- Consultations (Patient visit diagnostic history with tenant isolation)
- Mapping Verifications (Human-in-the-Loop review queue)
- Audit Logs (Immutable compliance tracking)
"""

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from backend.config import resolve_db_path
from backend.services.security import hash_password, hash_api_key

DB_PATH = resolve_db_path()

_thread_local = threading.local()
_pooled_conns_lock = threading.Lock()
_pooled_conns: list[sqlite3.Connection] = []


def get_db_path() -> str:
    """Return active SQLite path dynamically (respecting AYUSH_DB_PATH overrides)."""
    return resolve_db_path() or DB_PATH


def _configure_connection(con: sqlite3.Connection) -> sqlite3.Connection:
    """Apply safe high-throughput SQLite PRAGMAs including foreign key enforcement."""
    try:
        con.execute("PRAGMA foreign_keys=ON;")
        con.execute("PRAGMA journal_mode=WAL;")
        con.execute("PRAGMA synchronous=NORMAL;")
        con.execute("PRAGMA busy_timeout=5000;")
        con.execute("PRAGMA temp_store=MEMORY;")
        con.execute("PRAGMA cache_size=-8000;")
    except sqlite3.Error:
        pass
    return con


def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Return a thread-local pooled SQLite connection with WAL & busy_timeout enabled."""
    target = os.path.abspath(db_path or get_db_path())
    pool = getattr(_thread_local, "pool", None)
    if pool is None:
        pool = {}
        _thread_local.pool = pool
    con = pool.get(target)
    if con is not None:
        try:
            con.execute("SELECT 1")
            return con
        except sqlite3.Error:
            try:
                con.close()
            except Exception:
                pass
            pool.pop(target, None)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    con = sqlite3.connect(target, check_same_thread=False)
    _configure_connection(con)
    pool[target] = con
    with _pooled_conns_lock:
        _pooled_conns.append(con)
    return con


@contextmanager
def db_session(db_path: str | None = None, commit: bool = False):
    """Context manager yielding a pooled SQLite connection without closing the pool handle."""
    con = get_db_connection(db_path)
    try:
        yield con
        if commit:
            con.commit()
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise


def close_pooled_connections() -> None:
    """Close all pooled SQLite connections cleanly (used on shutdown and test cleanup)."""
    with _pooled_conns_lock:
        for con in list(_pooled_conns):
            try:
                con.close()
            except Exception:
                pass
        _pooled_conns.clear()
    if hasattr(_thread_local, "pool"):
        _thread_local.pool.clear()


def ensure_runtime_schema(db_path: str | None = None) -> None:
    """
    Non-destructive schema & index migration run at startup.
    Never overwrites existing users, mappings, or clinical records.
    """
    con = get_db_connection(db_path)
    cur = con.cursor()

    def ensure_column(table: str, col: str, col_type: str, default_val: str = "''"):
        try:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type} DEFAULT {default_val}")
        except sqlite3.OperationalError:
            pass

    cur.execute("""
        CREATE TABLE IF NOT EXISTS rate_limits (
            rate_key TEXT PRIMARY KEY,
            failures_json TEXT NOT NULL,
            updated_at REAL NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_sessions (
            session_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            role TEXT NOT NULL,
            tenant_id TEXT NOT NULL DEFAULT 'ten-community',
            ip_address TEXT,
            user_agent TEXT,
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0,
            revoked_at TEXT
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS revoked_tokens (
            token_hash TEXT PRIMARY KEY,
            revoked_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS sync_outbox (
            id TEXT PRIMARY KEY,
            collection_name TEXT NOT NULL,
            doc_key TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            next_retry_at TEXT,
            created_at TEXT NOT NULL,
            synced_at TEXT,
            UNIQUE(collection_name, doc_key)
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS mapping_verification_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            verification_id INTEGER NOT NULL,
            source_code TEXT NOT NULL,
            previous_status TEXT,
            new_status TEXT NOT NULL,
            reviewer_id TEXT,
            reviewer_name TEXT,
            reviewer_role TEXT,
            comments TEXT,
            changed_at TEXT NOT NULL
        );
    """)

    # --- AYUSHBridge 2.0 Patient Health Companion Tables ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS skin_assessments (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            patient_id TEXT,
            body_area TEXT NOT NULL,
            duration_text TEXT,
            symptoms_json TEXT NOT NULL DEFAULT '{}',
            allergies_text TEXT DEFAULT '',
            medications_text TEXT DEFAULT '',
            emergency_flagged INTEGER NOT NULL DEFAULT 0,
            emergency_reasons_json TEXT DEFAULT '[]',
            image_paths_json TEXT NOT NULL DEFAULT '[]',
            image_quality_json TEXT DEFAULT '[]',
            vision_provider TEXT DEFAULT 'none',
            vision_model TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'completed',
            urgency_level TEXT NOT NULL DEFAULT 'routine',
            ai_summary_json TEXT NOT NULL DEFAULT '{}',
            shared_with_doctor INTEGER NOT NULL DEFAULT 0,
            doctor_reviewed INTEGER NOT NULL DEFAULT 0,
            doctor_notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS symptom_assessments (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            patient_id TEXT,
            body_regions_json TEXT NOT NULL DEFAULT '[]',
            symptoms_json TEXT NOT NULL DEFAULT '[]',
            duration_text TEXT DEFAULT '',
            severity TEXT DEFAULT 'mild',
            frequency TEXT DEFAULT 'occasional',
            associated_symptoms_json TEXT DEFAULT '[]',
            history_text TEXT DEFAULT '',
            medications_text TEXT DEFAULT '',
            allergies_text TEXT DEFAULT '',
            emergency_flagged INTEGER NOT NULL DEFAULT 0,
            urgency_level TEXT NOT NULL DEFAULT 'routine',
            ai_assessment_json TEXT NOT NULL DEFAULT '{}',
            shared_with_doctor INTEGER NOT NULL DEFAULT 0,
            doctor_reviewed INTEGER NOT NULL DEFAULT 0,
            doctor_notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS health_measurements (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            patient_id TEXT,
            metric_type TEXT NOT NULL,
            value_numeric REAL,
            value_secondary REAL,
            value_text TEXT,
            unit TEXT DEFAULT '',
            source_type TEXT NOT NULL DEFAULT 'patient_entered',
            notes TEXT DEFAULT '',
            recorded_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS patient_allergies (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            patient_id TEXT,
            allergen TEXT NOT NULL,
            reaction TEXT DEFAULT '',
            severity TEXT DEFAULT 'moderate',
            source_type TEXT NOT NULL DEFAULT 'patient_entered',
            created_at TEXT NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS patient_medications (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            patient_id TEXT,
            medication_name TEXT NOT NULL,
            dosage TEXT DEFAULT '',
            frequency TEXT DEFAULT '',
            purpose TEXT DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1,
            source_type TEXT NOT NULL DEFAULT 'patient_entered',
            created_at TEXT NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS patient_consents (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            patient_id TEXT,
            consent_type TEXT NOT NULL,
            granted INTEGER NOT NULL DEFAULT 0,
            granted_to_doctor_id TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, consent_type)
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS appointments (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            patient_id TEXT,
            doctor_id TEXT NOT NULL,
            doctor_name TEXT NOT NULL,
            doctor_specialty TEXT DEFAULT '',
            hospital_name TEXT DEFAULT '',
            appointment_date TEXT NOT NULL,
            appointment_type TEXT DEFAULT 'in_person',
            reason TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'scheduled',
            shared_summary_id TEXT,
            created_at TEXT NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS health_reminders (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'medication',
            due_at TEXT NOT NULL,
            recurrence TEXT DEFAULT 'once',
            is_completed INTEGER NOT NULL DEFAULT 0,
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS doctor_summaries (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            patient_id TEXT,
            doctor_id TEXT,
            title TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            patient_approved INTEGER NOT NULL DEFAULT 0,
            shared_at TEXT,
            created_at TEXT NOT NULL
        );
    """)

    ensure_column("users", "token_version", "INTEGER", "1")
    ensure_column("users", "preferred_language", "TEXT", "'en'")
    ensure_column("users", "specialty", "TEXT", "''")
    ensure_column("patients", "is_archived", "INTEGER", "0")
    ensure_column("patients", "owner_user_id", "TEXT", "''")
    ensure_column("consultations", "updated_at", "TEXT", "''")
    ensure_column("audit_logs", "prev_hash", "TEXT", "''")
    ensure_column("audit_logs", "entry_hash", "TEXT", "''")
    ensure_column("concept_mappings", "relationship_type", "TEXT", "'equivalent'")
    ensure_column("concept_mappings", "provenance", "TEXT", "'AYUSH-WHO-Crosswalk'")

    index_statements = [
        "CREATE INDEX IF NOT EXISTS idx_users_username_lower ON users(LOWER(username))",
        "CREATE INDEX IF NOT EXISTS idx_users_email_lower ON users(LOWER(email))",
        "CREATE INDEX IF NOT EXISTS idx_users_tenant_role ON users(tenant_id, role, is_active)",
        "CREATE INDEX IF NOT EXISTS idx_patients_tenant_created ON patients(tenant_id, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_patients_owner ON patients(owner_user_id)",
        "CREATE INDEX IF NOT EXISTS idx_consultations_patient_visit ON consultations(patient_id, visit_date DESC)",
        "CREATE INDEX IF NOT EXISTS idx_consultations_practitioner ON consultations(practitioner_id, visit_date DESC)",
        "CREATE INDEX IF NOT EXISTS idx_consultations_tenant ON consultations(tenant_id, visit_date DESC)",
        "CREATE INDEX IF NOT EXISTS idx_verifications_status_conf ON mapping_verifications(status, ai_confidence DESC)",
        "CREATE INDEX IF NOT EXISTS idx_ver_hist_vid ON mapping_verification_history(verification_id, changed_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_sync_outbox_status ON sync_outbox(status, next_retry_at)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_ts ON audit_logs(timestamp DESC)",
        "CREATE INDEX IF NOT EXISTS idx_user_activity_uid ON user_activity_logs(user_id, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id, revoked)",
        "CREATE INDEX IF NOT EXISTS idx_reset_tokens_lookup ON password_reset_tokens(token, used)",
        "CREATE INDEX IF NOT EXISTS idx_ai_chat_logs_user ON ai_chat_logs(user_id, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_skin_assess_user ON skin_assessments(user_id, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_sym_assess_user ON symptom_assessments(user_id, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_meas_user ON health_measurements(user_id, recorded_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_appt_user ON appointments(user_id, appointment_date ASC)",
        "CREATE INDEX IF NOT EXISTS idx_rem_user ON health_reminders(user_id, due_at ASC)",
    ]
    for stmt in index_statements:
        try:
            cur.execute(stmt)
        except sqlite3.OperationalError:
            pass
    con.commit()


def init_healthcare_tables():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    # Migrate columns if existing tables lack tenant_id / password_hash
    def ensure_column(table: str, col: str, col_type: str, default_val: str = "''"):
        try:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type} DEFAULT {default_val}")
        except sqlite3.OperationalError:
            pass  # already exists

    # 1. Tenants / Organizations Table (Multi-Tenancy)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS tenants (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        slug TEXT UNIQUE NOT NULL,
        tier TEXT NOT NULL DEFAULT 'free', -- free, pro, enterprise
        plan_name TEXT NOT NULL DEFAULT 'Community Free',
        monthly_api_quota INTEGER NOT NULL DEFAULT 1000,
        api_calls_used INTEGER NOT NULL DEFAULT 0,
        practitioner_seats INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'active', -- active, trial, suspended
        created_at TEXT NOT NULL
    );
    """)

    # 2. Users Table (with real password_hash, tenant_id, is_active)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL DEFAULT 'ten-community',
        username TEXT UNIQUE NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        role TEXT NOT NULL, -- admin, doctor, ayush_practitioner, terminology_expert, researcher
        hospital_name TEXT NOT NULL,
        registration_id TEXT,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        FOREIGN KEY (tenant_id) REFERENCES tenants(id)
    );
    """)

    # 3. API Keys Table (for HIS/EHR SaaS monetization & quota metering)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS api_keys (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        name TEXT NOT NULL,
        key_prefix TEXT NOT NULL,
        key_hash TEXT NOT NULL UNIQUE,
        monthly_quota INTEGER NOT NULL DEFAULT 50000,
        calls_count INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        last_used_at TEXT,
        FOREIGN KEY (tenant_id) REFERENCES tenants(id),
        FOREIGN KEY (user_id) REFERENCES users(id)
    );
    """)

    # 4. Patients Table (ABDM compliant with tenant isolation)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS patients (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL DEFAULT 'ten-community',
        abha_id TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        age INTEGER NOT NULL,
        gender TEXT NOT NULL,
        blood_group TEXT,
        contact TEXT,
        address TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY (tenant_id) REFERENCES tenants(id)
    );
    """)

    # 5. Consultations Table
    cur.execute("""
    CREATE TABLE IF NOT EXISTS consultations (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL DEFAULT 'ten-community',
        patient_id TEXT NOT NULL,
        practitioner_id TEXT NOT NULL,
        practitioner_name TEXT NOT NULL,
        encounter_id TEXT NOT NULL,
        visit_date TEXT NOT NULL,
        diagnosis_text TEXT NOT NULL,
        namaste_code TEXT NOT NULL,
        namaste_display TEXT NOT NULL,
        icd11_tm2_code TEXT NOT NULL,
        icd11_tm2_display TEXT NOT NULL,
        icd11_bio_code TEXT,
        icd11_bio_display TEXT,
        fhir_condition_id TEXT NOT NULL,
        clinical_status TEXT DEFAULT 'active',
        verification_status TEXT DEFAULT 'confirmed',
        notes TEXT,
        FOREIGN KEY (tenant_id) REFERENCES tenants(id),
        FOREIGN KEY (patient_id) REFERENCES patients(id)
    );
    """)

    # 6. Human-in-the-Loop Mapping Verification Queue
    cur.execute("""
    CREATE TABLE IF NOT EXISTS mapping_verifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        mapping_id INTEGER,
        system_type TEXT NOT NULL,
        source_code TEXT NOT NULL,
        source_display TEXT NOT NULL,
        native_script TEXT,
        target_code TEXT NOT NULL,
        target_display TEXT NOT NULL,
        biomedical_code TEXT,
        biomedical_display TEXT,
        status TEXT NOT NULL DEFAULT 'pending', -- pending, under_review, approved, rejected
        reviewer_id TEXT,
        reviewer_name TEXT,
        reviewer_role TEXT,
        comments TEXT,
        review_date TEXT,
        ai_confidence REAL NOT NULL,
        match_strategy TEXT NOT NULL,
        explainability TEXT
    );
    """)

    # 7. Audit Logs Table (HIPAA / ABDM auditability with tenant isolation)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id TEXT NOT NULL DEFAULT 'ten-community',
        timestamp TEXT NOT NULL,
        user_id TEXT NOT NULL,
        user_name TEXT NOT NULL,
        user_role TEXT NOT NULL,
        action TEXT NOT NULL,
        details TEXT NOT NULL,
        entity_type TEXT NOT NULL,
        entity_id TEXT
    );
    """)

    # 8. AI Chat Sessions Table
    cur.execute("""
    CREATE TABLE IF NOT EXISTS ai_chat_sessions (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        title TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # 9. AI Chat Logs Table
    cur.execute("""
    CREATE TABLE IF NOT EXISTS ai_chat_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT,
        session_id TEXT,
        question TEXT NOT NULL,
        response TEXT NOT NULL,
        retrieved_concepts TEXT,
        retrieved_codes TEXT,
        response_status TEXT NOT NULL DEFAULT 'success',
        response_time_ms INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL,
        FOREIGN KEY (session_id) REFERENCES ai_chat_sessions(id) ON DELETE CASCADE
    );
    """)

    # 10. Dataset Versions Table
    cur.execute("""
    CREATE TABLE IF NOT EXISTS dataset_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dataset_name TEXT NOT NULL,
        version TEXT NOT NULL,
        category TEXT NOT NULL,
        record_count INTEGER NOT NULL,
        source_file TEXT NOT NULL,
        checksum TEXT,
        status TEXT NOT NULL DEFAULT 'active',
        imported_at TEXT NOT NULL,
        imported_by TEXT DEFAULT 'system',
        quality_score REAL DEFAULT 1.0,
        notes TEXT
    );
    """)

    # 11. User Activity Logs Table
    cur.execute("""
    CREATE TABLE IF NOT EXISTS user_activity_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        activity_type TEXT NOT NULL,
        details TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # 12. Password Reset Tokens Table
    cur.execute("""
    CREATE TABLE IF NOT EXISTS password_reset_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        token TEXT UNIQUE NOT NULL,
        expires_at TEXT NOT NULL,
        used INTEGER DEFAULT 0,
        created_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # 13. System Settings Table
    cur.execute("""
    CREATE TABLE IF NOT EXISTS system_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'general',
        description TEXT,
        updated_at TEXT NOT NULL,
        updated_by TEXT DEFAULT 'system'
    );
    """)

    # 14. Admin Notifications Center Table
    cur.execute("""
    CREATE TABLE IF NOT EXISTS system_notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        severity TEXT NOT NULL DEFAULT 'info', -- info, warning, critical, success
        category TEXT NOT NULL DEFAULT 'system', -- security, mapping, database, user, api
        is_read INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        link TEXT
    );
    """)

    # 15. Server-Side Authenticated Sessions Table
    cur.execute("""
    CREATE TABLE IF NOT EXISTS user_sessions (
        session_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        role TEXT NOT NULL,
        tenant_id TEXT NOT NULL DEFAULT 'ten-community',
        ip_address TEXT,
        user_agent TEXT,
        created_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked INTEGER NOT NULL DEFAULT 0,
        revoked_at TEXT,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # 16. Revoked Token Digest Table (supports logout invalidation of standalone JWTs)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS revoked_tokens (
        token_hash TEXT PRIMARY KEY,
        revoked_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    """)

    # 17. Patient & AI Assistant Uploaded Documents (PDFs & Images with OCR text)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS patient_documents (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL DEFAULT 'ten-community',
        patient_id TEXT,
        uploaded_by TEXT NOT NULL,
        filename TEXT NOT NULL,
        content_type TEXT NOT NULL,
        file_ext TEXT NOT NULL,
        file_size INTEGER NOT NULL DEFAULT 0,
        storage_path TEXT NOT NULL,
        extraction_method TEXT NOT NULL DEFAULT 'unknown',
        page_count INTEGER NOT NULL DEFAULT 1,
        extracted_text_enc TEXT,
        extracted_preview TEXT,
        detected_codes_json TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY (tenant_id) REFERENCES tenants(id),
        FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE
    );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_patient_docs_patient ON patient_documents(patient_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_patient_docs_tenant ON patient_documents(tenant_id);")

    # Default system settings seed
    default_settings = [
        ("app_name", "AYUSHBridge Enterprise Platform", "general", "Platform display name", datetime.now(timezone.utc).isoformat(), "system"),
        ("app_description", "FHIR R4 Smart Terminology Mapping for NAMASTE & ICD-11 TM2", "general", "Platform subtitle", datetime.now(timezone.utc).isoformat(), "system"),
        ("default_user_role", "doctor", "security", "Default role assigned upon registration", datetime.now(timezone.utc).isoformat(), "system"),
        ("allow_registration", "true", "security", "Allow open clinician and researcher registration", datetime.now(timezone.utc).isoformat(), "system"),
        ("maintenance_mode", "false", "operations", "Enable global maintenance mode window", datetime.now(timezone.utc).isoformat(), "system"),
        ("session_timeout_minutes", "60", "security", "JWT and web session idle timeout", datetime.now(timezone.utc).isoformat(), "system"),
        ("require_mfa_for_admins", "false", "security", "Require two-factor verification for admin accounts", datetime.now(timezone.utc).isoformat(), "system"),
        ("auto_audit_logging", "true", "compliance", "Log all read/write actions to immutable audit log", datetime.now(timezone.utc).isoformat(), "system"),
        ("fhir_validation_strict", "true", "clinical", "Strict FHIR R4 Condition conformance validation", datetime.now(timezone.utc).isoformat(), "system")
    ]
    for k, v, cat, desc, up_at, up_by in default_settings:
        cur.execute("""
            INSERT OR IGNORE INTO system_settings (key, value, category, description, updated_at, updated_by)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (k, v, cat, desc, up_at, up_by))

    # Ensure all tables have required columns if previously created without them
    ensure_column("users", "tenant_id", "TEXT", "'ten-community'")
    ensure_column("users", "password_hash", "TEXT", "''")
    ensure_column("users", "is_active", "INTEGER", "1")
    ensure_column("patients", "tenant_id", "TEXT", "'ten-community'")
    ensure_column("consultations", "tenant_id", "TEXT", "'ten-community'")
    ensure_column("audit_logs", "tenant_id", "TEXT", "'ten-community'")

    # --- Seed Tenants ---
    tenants_data = [
        ("ten-aiia", "All India Institute of Ayurveda (AIIA)", "aiia-delhi", "enterprise", "Institutional Campus License", 250000, 1420, 25, "active", "2026-01-01T00:00:00Z"),
        ("ten-apollo", "Apollo AYUSH Integrated Wellness", "apollo-ayush", "pro", "Clinic Workspace Pro", 50000, 890, 5, "active", "2026-01-15T00:00:00Z"),
        ("ten-nis", "National Institute of Siddha (NIS)", "nis-chennai", "enterprise", "Institutional Campus License", 250000, 430, 20, "active", "2026-01-10T00:00:00Z"),
        ("ten-community", "Community Health Center & ABDM Sandbox", "abdm-sandbox", "free", "Community Free Tier", 1000, 154, 2, "active", "2026-01-01T00:00:00Z")
    ]
    cur.executemany("""
    INSERT OR REPLACE INTO tenants 
    (id, name, slug, tier, plan_name, monthly_api_quota, api_calls_used, practitioner_seats, status, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, tenants_data)

    # Common default hashed password for demo accounts: "ayushbridge2026"
    default_pw_hash = hash_password("ayushbridge2026")

    # --- Seed Users with PBKDF2 Password Hashes and Tenant IDs ---
    users_data = [
        ("usr-001", "ten-aiia", "dr.sharma", "a.sharma@ayushbridge.org", default_pw_hash, "Dr. Amit Sharma", "ayush_practitioner", "All India Institute of Ayurveda, New Delhi", "AYU-REG-84920", 1, "2026-01-15T09:00:00Z"),
        ("usr-002", "ten-apollo", "dr.mehta", "r.mehta@apollo.org", default_pw_hash, "Dr. Rajesh Mehta", "doctor", "Apollo Hospitals, Bangalore", "MCI-58291", 1, "2026-02-10T11:30:00Z"),
        ("usr-003", "ten-nis", "prof.swaminathan", "k.swaminathan@cims.res.in", default_pw_hash, "Prof. K. Swaminathan", "terminology_expert", "National Institute of Siddha, Chennai", "SID-FAC-1002", 1, "2026-01-05T08:15:00Z"),
        ("usr-004", "ten-aiia", "priya.desai", "admin@ayushbridge.org", default_pw_hash, "Priya Desai", "admin", "Ministry of AYUSH Informatics Directorate", "GOI-ADM-004", 1, "2026-01-01T00:00:00Z"),
        ("usr-005", "ten-community", "dr.rostova", "e.rostova@who-collaborating.org", default_pw_hash, "Dr. Elena Rostova", "researcher", "WHO Collaborating Centre for Traditional Medicine", "WHO-RES-7721", 1, "2026-03-01T14:20:00Z"),
    ]
    cur.executemany("""
    INSERT OR REPLACE INTO users 
    (id, tenant_id, username, email, password_hash, full_name, role, hospital_name, registration_id, is_active, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, users_data)

    # --- Seed Initial API Keys ---
    demo_raw_key_1 = "ayush_live_a1b2c3d4e5f6789012345678901234567890abcd"
    demo_raw_key_2 = "ayush_live_fedcba098765432109876543210987654321ef01"
    api_keys_data = [
        ("apk-001", "ten-apollo", "usr-002", "Apollo HIS Production Gateway", "ayush_live_a1b2c3...", hash_api_key(demo_raw_key_1), 50000, 890, 1, "2026-02-15T10:00:00Z", "2026-11-16T14:20:00Z"),
        ("apk-002", "ten-aiia", "usr-001", "AIIA Research & EHR Pipeline", "ayush_live_fedcba...", hash_api_key(demo_raw_key_2), 250000, 1420, 1, "2026-01-20T09:00:00Z", "2026-11-17T08:15:00Z")
    ]
    cur.executemany("""
    INSERT OR REPLACE INTO api_keys
    (id, tenant_id, user_id, name, key_prefix, key_hash, monthly_quota, calls_count, is_active, created_at, last_used_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, api_keys_data)

    from backend.services.crypto_vault import encrypt_field

    # --- Seed Synthetic Patients (PII encrypted at rest via AES-256-GCM) ---
    patients_data = [
        ("pt-101", "ten-aiia", encrypt_field("91-4829-1049-5501"), "Rajesh Kumar Verma", 48, "Male", "B+", encrypt_field("+91-9845012345"), encrypt_field("Indira Nagar, New Delhi"), "2026-10-01T10:00:00Z"),
        ("pt-102", "ten-apollo", encrypt_field("91-7720-3948-1122"), "Sunita Devi Patel", 52, "Female", "O+", encrypt_field("+91-9876543210"), encrypt_field("Ellis Bridge, Ahmedabad"), "2026-10-05T11:15:00Z"),
        ("pt-103", "ten-apollo", encrypt_field("91-3312-8874-9900"), "Mohammad Tariq Arif", 39, "Male", "A+", encrypt_field("+91-9988776655"), encrypt_field("Charminar Road, Hyderabad"), "2026-10-12T14:30:00Z"),
        ("pt-104", "ten-nis", encrypt_field("91-6641-2299-4455"), "Lakshmi Narayanan", 61, "Female", "AB+", encrypt_field("+91-9443322110"), encrypt_field("Mylapore, Chennai"), "2026-10-18T09:45:00Z"),
        ("pt-105", "ten-community", encrypt_field("91-8899-5566-3322"), "Gurpreet Singh Gill", 44, "Male", "B-", encrypt_field("+91-9811223344"), encrypt_field("Model Town, Ludhiana"), "2026-10-25T16:20:00Z")
    ]
    cur.executemany("""
    INSERT OR REPLACE INTO patients 
    (id, tenant_id, abha_id, name, age, gender, blood_group, contact, address, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, patients_data)

    # --- Seed Initial Consultations (clinical notes encrypted at rest) ---
    consultations_data = [
        ("cns-901", "ten-aiia", "pt-101", "usr-001", "Dr. Amit Sharma", "ENC-2026-11-8902", "2026-11-10", "vAtasa~jcayaH (Accumulation of Vata pattern)", "AAA-1", "vAtasa~jcayaH", "SR11", "Accumulation of Vata pattern (TM2)", "MG22", "Vata accumulation disorder", "ayush-cond-8f4b1092", "active", "confirmed", encrypt_field("Abdominal fullness, mild stiffness, aversion to cold weather.")),
        ("cns-902", "ten-apollo", "pt-102", "usr-001", "Dr. Amit Sharma", "ENC-2026-11-8903", "2026-11-12", "Prameha (Type 2 Diabetes Mellitus)", "AYU-MOR-0189", "Prameha", "TM2-AYU-1120", "Prameha metabolic disorder (TM2)", "5A11", "Type 2 diabetes mellitus", "ayush-cond-7a9c3321", "active", "confirmed", encrypt_field("Polyuria, mild polydipsia, fasting blood glucose 142 mg/dL. Initiating Nishamalaki.")),
        ("cns-903", "ten-apollo", "pt-103", "usr-002", "Dr. Rajesh Mehta", "ENC-2026-11-8904", "2026-11-14", "Shaqīqa (Unani Migraine)", "A-2", "Shaqīqa", "SK01", "Migraine disorder (TM2)", "8A80", "Migraine", "ayush-cond-4b11e890", "active", "confirmed", encrypt_field("Unilateral pulsating temporal headache with photophobia. Safra (yellow bile) aggravation noted.")),
        ("cns-904", "ten-nis", "pt-104", "usr-003", "Prof. K. Swaminathan", "ENC-2026-11-8905", "2026-11-15", "Kāḷañcakappaṭai (Siddha Psoriasis)", "BD", "Kāḷañcakappaṭai", "SN4A", "Psoriasis disorder (TM2)", "EA90", "Psoriasis", "ayush-cond-99ff2104", "active", "confirmed", encrypt_field("Chronic scaling erythematous plaques on bilateral extensor surfaces. Azhal humour derangement."))
    ]
    cur.executemany("""
    INSERT OR REPLACE INTO consultations 
    (id, tenant_id, patient_id, practitioner_id, practitioner_name, encounter_id, visit_date, diagnosis_text, namaste_code, namaste_display, icd11_tm2_code, icd11_tm2_display, icd11_bio_code, icd11_bio_display, fhir_condition_id, clinical_status, verification_status, notes)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, consultations_data)

    # --- Seed Initial Verifications ---
    verifications_data = [
        (1, 1, "Ayurveda", "AAA-1", "vAtasa~jcayaH", "वातसञ्चयः", "SR11", "Accumulation of Vata pattern (TM2)", "MG22", "General fatigue / Vata accumulation pattern", "approved", "usr-003", "Prof. K. Swaminathan", "terminology_expert", "Direct 1-to-1 equivalence confirmed in WHO TM2 Chapter 26.", "2026-11-10T14:30:00Z", 1.0, "exact_code", "Exact code match from official Ministry of AYUSH - WHO TM2 crosswalk table."),
        (2, 6, "Ayurveda", "AAB-1", "atipralApaH (kEvalavAta)", "अतिप्रलापः", "SQ00", "Delirium disorder (TM2)", "6D70", "Delirium", "approved", "usr-003", "Prof. K. Swaminathan", "terminology_expert", "Delirium clinical features match acute Vata derangement.", "2026-11-11T16:00:00Z", 0.98, "exact_name", "Primary display name exact match; pathology corresponds to neuropsychiatric TM2 module."),
        (3, 405, "Unani", "A-2.1", "Shaqīqa Ḥārra", "شقیقہ حارہ", "SK01", "Migraine disorder (TM2)", "8A80", "Migraine", "under_review", "usr-003", "Prof. K. Swaminathan", "terminology_expert", "Checking whether acute hot-type migraine should map to narrower qualifier.", "2026-11-15T11:20:00Z", 0.94, "lexical_semantic", "Lexical match on Shaqiqa; hot type indicates Dam/Safra predominance."),
        (4, 802, "Siddha", "BD", "Kāḷañcakappaṭai", "காளஞ்சகப்படை", "SN4A", "Psoriasis disorder (TM2)", "EA90", "Psoriasis", "pending", None, None, None, None, None, 0.92, "lexical_semantic", "Siddha azhal dermatosis matches Psoriasis TM2 description."),
        (5, 803, "Siddha", "BF", "Karappāṉ", "கரப்பான்", "SN43", "Eczema disorder (TM2)", "EA80", "Dermatitis or eczema", "pending", None, None, None, None, None, 0.91, "lexical_semantic", "Eczematous itching lesion matches eczema disorder in TM2 dermatology."),
        (6, 12, "Ayurveda", "AAB-7", "arasaj~jatA (kEvalavAta)", "अरासज्ञता", "SM1P", "Ageusia disorder (TM2)", "MB51", "Ageusia (loss of taste)", "pending", None, None, None, None, None, 0.89, "trigram_fuzzy", "Loss of taste sensation correlates with sensory disorder SM1P."),
        (7, 450, "Unani", "A-13", "Sahar", "سہر", "SQ24", "Insomnia disorder (TM2)", "7A00", "Insomnia disorder", "pending", None, None, None, None, None, 0.93, "synonym", "Sahar in Unani medicine defines sleeplessness due to dryness in brain tissues."),
        (8, 205, "Ayurveda", "AAC-3", "amlakaH", "अम्लकः", "SA53", "Epigastric upset disorder (TM1)", "DA22", "Functional dyspepsia", "pending", None, None, None, None, None, 0.78, "definition_keyword", "Sour belching and acid reflux. Mapped to TM1 epigastric upset; TM2 equivalent pending validation.")
    ]
    cur.executemany("""
    INSERT OR REPLACE INTO mapping_verifications
    (id, mapping_id, system_type, source_code, source_display, native_script, target_code, target_display, biomedical_code, biomedical_display, status, reviewer_id, reviewer_name, reviewer_role, comments, review_date, ai_confidence, match_strategy, explainability)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, verifications_data)

    # --- Seed Initial Audit Logs ---
    audit_data = [
        ("ten-aiia", "2026-11-10T09:00:00Z", "usr-004", "Priya Desai", "admin", "SYSTEM_STARTUP", "AYUSHBridge multi-tenant engine initialized with 7,358 morbidity codes.", "SYSTEM", "ayushbridge-core"),
        ("ten-nis", "2026-11-10T14:30:00Z", "usr-003", "Prof. K. Swaminathan", "terminology_expert", "MAPPING_APPROVED", "Approved concept mapping AAA-1 -> SR11 (Accumulation of Vata pattern).", "ConceptMap", "AAA-1"),
        ("ten-aiia", "2026-11-11T16:00:00Z", "usr-003", "Prof. K. Swaminathan", "terminology_expert", "MAPPING_APPROVED", "Approved concept mapping AAB-1 -> SQ00 (Delirium disorder).", "ConceptMap", "AAB-1"),
        ("ten-aiia", "2026-11-12T10:15:00Z", "usr-001", "Dr. Amit Sharma", "ayush_practitioner", "CONDITION_CREATED", "Generated dual-coded FHIR Condition ayush-cond-8f4b1092 for patient 91-4829-1049-5501.", "Condition", "ayush-cond-8f4b1092"),
        ("ten-apollo", "2026-11-14T11:45:00Z", "usr-002", "Dr. Rajesh Mehta", "doctor", "CONDITION_CREATED", "Generated dual-coded FHIR Condition ayush-cond-4b11e890 for patient 91-3312-8874-9900.", "Condition", "ayush-cond-4b11e890"),
        ("ten-nis", "2026-11-15T11:20:00Z", "usr-003", "Prof. K. Swaminathan", "terminology_expert", "STATUS_CHANGED", "Moved mapping A-2.1 -> SK01 to under_review for subtype clarification.", "MappingVerification", "3")
    ]
    cur.executemany("""
    INSERT OR REPLACE INTO audit_logs (tenant_id, timestamp, user_id, user_name, user_role, action, details, entity_type, entity_id)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, audit_data)

    con.commit()
    con.close()
    print("[Healthcare DB] Multi-tenancy, API keys, and salted PBKDF2 user authentication schema initialized successfully.")


def restore_database_from_backup(backup_filename: str, db_path: str | None = None) -> dict:
    """
    Safely restore an SQLite snapshot from `data/backups/` after integrity verification,
    creating a pre-restore safety snapshot first.
    """
    safe_name = os.path.basename((backup_filename or "").strip())
    if not safe_name or not safe_name.endswith(".db") or safe_name != backup_filename.strip():
        raise ValueError("Invalid backup filename; must be a .db file inside data/backups/.")

    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    backups_dir = os.path.join(base_dir, "data", "backups")
    backup_path = os.path.join(backups_dir, safe_name)
    if not os.path.isfile(backup_path):
        raise FileNotFoundError(f"Backup snapshot '{safe_name}' not found.")

    # Verify snapshot integrity before touching live database
    chk_con = sqlite3.connect(backup_path)
    try:
        chk = chk_con.execute("PRAGMA integrity_check").fetchall()
        if chk != [("ok",)]:
            raise ValueError(f"Backup snapshot integrity check failed: {chk}")
    finally:
        chk_con.close()

    target_db = os.path.abspath(db_path or get_db_path())
    os.makedirs(backups_dir, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    safety_name = f"pre_restore_safety_{ts}.db"
    safety_path = os.path.join(backups_dir, safety_name)

    if os.path.exists(target_db):
        s_src = sqlite3.connect(target_db)
        s_dst = sqlite3.connect(safety_path)
        with s_dst:
            s_src.backup(s_dst)
        s_dst.close()
        s_src.close()

    close_pooled_connections()

    b_src = sqlite3.connect(backup_path)
    b_dst = sqlite3.connect(target_db)
    with b_dst:
        b_src.backup(b_dst)
    b_dst.close()
    b_src.close()

    ensure_runtime_schema(target_db)
    return {
        "restored_from": safe_name,
        "safety_backup": safety_name,
        "target_db": target_db,
        "integrity": "ok",
    }


if __name__ == "__main__":
    init_healthcare_tables()
