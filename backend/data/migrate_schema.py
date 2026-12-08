"""
AYUSHBridge Database Schema Migration
Creates:
- ai_chat_sessions
- ai_chat_logs
- dataset_versions
- user_activity_logs
- password_reset_tokens
Adds indexes and seeds initial version & activity data.
"""

import sqlite3
import os
from datetime import datetime, timezone

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "ayushbridge.db")

def run_migration():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    # 1. AI Chat Sessions Table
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

    # 2. AI Chat Logs Table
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

    # 3. Dataset Versions Table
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

    # 4. User Activity Logs Table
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

    # 5. Password Reset Tokens Table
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

    # Indexes for performance
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chat_logs_user ON ai_chat_logs(user_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chat_logs_session ON ai_chat_logs(session_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chat_logs_created ON ai_chat_logs(created_at);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chat_sessions_user ON ai_chat_sessions(user_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_activity_user ON user_activity_logs(user_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_activity_created ON user_activity_logs(created_at);")

    # Seed Dataset Versions if empty
    ds_count = cur.execute("SELECT count(*) FROM dataset_versions").fetchone()[0]
    if ds_count == 0:
        datasets = [
            ("NAMASTE Ayurveda Morbidity Codes", "2024.1", "Ayurveda", 4128, "NATIONAL_AYURVEDA_MORBIDITY_CODES.xls", "sha256-ayu-9921", "active", "2026-01-10T10:00:00Z", "National Informatics Centre", 0.99, "Standardized Sanskrit and Diacritical Ayurvedic Morbidity Catalog"),
            ("NAMASTE Siddha Morbidity Codes", "2024.1", "Siddha", 1845, "NATIONAL_SIDDHA_MORBIDITY_CODES.xls", "sha256-sid-4412", "active", "2026-01-10T10:30:00Z", "National Institute of Siddha", 0.98, "Siddha Morbidity Codes with Tamil Unicode and Diagnostic Concepts"),
            ("NAMASTE Unani Morbidity Codes", "2024.1", "Unani", 1385, "NATIONAL_UNANI_MORBIDITY_CODES.xls", "sha256-una-7782", "active", "2026-01-10T11:00:00Z", "Central Council for Research in Unani Medicine", 0.98, "Unani Morbidity Codes with Arabic/Persian terms and Mahiyat al-Amrad definitions"),
            ("WHO ICD-11 Chapter 26 Traditional Medicine Module 2 (TM2)", "2024-01", "WHO ICD-11", 1120, "tm2_concepts.csv", "sha256-tm2-1120", "active", "2026-01-15T12:00:00Z", "WHO Collaborating Centre", 1.0, "WHO International Classification of Diseases 11th Revision Chapter 26 Traditional Medicine Module 2"),
            ("NAMASTE to ICD-11 TM2 Harmonized Crosswalk", "1.2.0", "Dual-Coding Map", 1403, "namaste_tm2_mapped.csv", "sha256-cw-1403", "active", "2026-01-20T14:00:00Z", "AYUSHBridge Expert Panel", 0.96, "Human-verified and AI-validated bidirectional crosswalk bindings")
        ]
        cur.executemany("""
        INSERT INTO dataset_versions 
        (dataset_name, version, category, record_count, source_file, checksum, status, imported_at, imported_by, quality_score, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, datasets)
        print(f"[Migration] Seeded {len(datasets)} dataset versions.")

    # Seed initial AI Chat session & logs for demo users if empty
    chat_count = cur.execute("SELECT count(*) FROM ai_chat_logs").fetchone()[0]
    if chat_count == 0:
        session_id_1 = "sess-demo-001"
        session_id_2 = "sess-demo-002"
        now_iso = datetime.now(timezone.utc).isoformat()
        sessions = [
            (session_id_1, "usr-001", "Clinical Dual-Coding Inquiry: Amavata", "2026-11-18T10:00:00Z", "2026-11-18T10:05:00Z"),
            (session_id_2, "usr-001", "Unani Shaqiqa Mapping Consultation", "2026-11-19T14:20:00Z", "2026-11-19T14:25:00Z"),
            ("sess-demo-003", "usr-002", "FHIR R4 Condition Representation Query", "2026-11-19T16:00:00Z", "2026-11-19T16:02:00Z"),
        ]
        cur.executemany("""
        INSERT INTO ai_chat_sessions (id, user_id, title, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        """, sessions)

        logs = [
            ("usr-001", session_id_1, "Explain Amavata in Ayurveda and its TM2 dual coding.", 
             "Amavata in Ayurveda is a systemic disease caused by the simultaneous aggravation of Vata Dosha and accumulation of Ama (toxic metabolic byproduct) in the Sandhi (joints). In AYUSHBridge, it dual-codes with WHO ICD-11 Chapter 26 Traditional Medicine Module 2 as SR11 (Vata pattern disorders) and biomedical crosswalk FA20 (Rheumatoid arthritis).",
             '["Amavata", "Accumulation of Vata pattern"]', '["AAA-1", "SR11", "FA20"]', "success", 125, "2026-11-18T10:01:00Z"),
            ("usr-001", session_id_1, "What is the official NAMASTE code for Amavata?",
             "In the National AYUSH Morbidity portal (NAMASTE), Amavata is coded under Ayurveda morbidity with primary national code AAA-1.",
             '["Amavata"]', '["AAA-1"]', "success", 85, "2026-11-18T10:04:00Z"),
            ("usr-001", session_id_2, "What is the TM2 code for Shaqiqa?",
             "Shaqīqa (شقیقہ) in Unani medicine refers to unilateral pulsating cephalalgia (migraine). In WHO ICD-11 TM2, it is classified under code SK01 (Migraine disorder, TM2) and correlates with biomedical MMS 8A80.",
             '["Shaqiqa", "Migraine disorder (TM2)"]', '["A-2", "SK01", "8A80"]', "success", 95, "2026-11-19T14:21:00Z"),
            ("usr-002", "sess-demo-003", "Explain how FHIR R4 represents a clinical condition.",
             "Under ABDM and HL7 FHIR R4 specifications, a clinical condition is represented as a Condition resource with parallel coding elements in Condition.code.coding: NAMASTE code preserving AYUSH nuances, ICD-11 TM2 code for global WHO reporting, and ICD-11 MMS code for biomedical analytics.",
             '["FHIR R4 Condition", "NRCES Condition"]', '["NRCES-PROFILE"]', "success", 110, "2026-11-19T16:01:00Z")
        ]
        cur.executemany("""
        INSERT INTO ai_chat_logs 
        (user_id, session_id, question, response, retrieved_concepts, retrieved_codes, response_status, response_time_ms, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, logs)
        print(f"[Migration] Seeded {len(logs)} AI chat logs.")

    # Seed initial user activity logs if empty
    act_count = cur.execute("SELECT count(*) FROM user_activity_logs").fetchone()[0]
    if act_count == 0:
        activities = [
            ("usr-001", "terminology_search", "Searched terminology for 'Amavata' in Ayurveda", "2026-11-18T09:50:00Z"),
            ("usr-001", "dual_coding", "Generated dual-coding for NAMASTE AAA-1 -> TM2 SR11", "2026-11-18T10:15:00Z"),
            ("usr-001", "fhir_generation", "Exported FHIR R4 Condition ayush-cond-8f4b1092", "2026-11-18T10:20:00Z"),
            ("usr-001", "ai_query", "Asked AI Assistant: 'Explain Amavata in Ayurveda'", "2026-11-18T10:01:00Z"),
            ("usr-002", "patient_consultation", "Recorded consultation for patient Sunita Devi Patel (pt-102)", "2026-11-19T11:30:00Z"),
            ("usr-003", "mapping_approval", "Approved concept mapping for AAB-1 -> SQ00", "2026-11-19T15:00:00Z")
        ]
        cur.executemany("""
        INSERT INTO user_activity_logs (user_id, activity_type, details, created_at)
        VALUES (?, ?, ?, ?)
        """, activities)
        print(f"[Migration] Seeded {len(activities)} user activity logs.")

    conn.commit()
    conn.close()
    print("[Migration] Database schema migration completed successfully.")

if __name__ == "__main__":
    run_migration()
