# AYUSHBridge Database Design

## 1. Primary Storage Engine: SQLite + FTS5 (`data/ayushbridge.db`)

- **PRAGMAs enabled per connection (`backend/data/healthcare_db.py`):**
  - `PRAGMA foreign_keys=ON`
  - `PRAGMA journal_mode=WAL`
  - `PRAGMA synchronous=NORMAL`
  - `PRAGMA busy_timeout=5000`
  - `PRAGMA temp_store=MEMORY`
  - `PRAGMA cache_size=-8000`

## 2. Core Tables & Relationships

| Table | Purpose | Key Indexes / Constraints |
| :--- | :--- | :--- |
| `tenants` | Multi-tenant clinical organizations & API quotas | `PRIMARY KEY (id)`, `UNIQUE(slug)` |
| `users` | Authenticated clinicians, experts, researchers, admins | `PRIMARY KEY (id)`, `idx_users_username_lower`, `idx_users_email_lower`, `idx_users_tenant_role`, `token_version` |
| `user_sessions` | Server-side session lifecycle & revocation | `PRIMARY KEY (session_id)`, `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE` |
| `revoked_tokens` | Revoked standalone JWT SHA-256 digests | `PRIMARY KEY (token_hash)` |
| `password_reset_tokens` | Single-use SHA-256 password reset tokens | `idx_reset_tokens_lookup` |
| `rate_limits` | Persistent brute-force login & reset rate windows | `PRIMARY KEY (rate_key)` |
| `patients` | Patient registry with AES-256-GCM encrypted `abha_id`, `contact`, `address` & soft archival (`is_archived`) | `idx_patients_tenant_created`, `FOREIGN KEY (tenant_id)` |
| `consultations` | Dual-coded visits with encrypted `notes` | `idx_consultations_patient_visit`, `idx_consultations_tenant`, `FOREIGN KEY (patient_id)` |
| `patient_documents` | Uploaded PDFs & medical images with encrypted OCR text (`extracted_text_enc`) & auto-detected codes | `idx_patient_docs_patient`, `idx_patient_docs_tenant` |
| `ayush_codes` + `ayush_fts` | 7,358 official NAMASTE concepts (2,910 Ayurveda, 1,926 Siddha, 2,522 Unani) + FTS5 index | `system`, `code`, `native_script` |
| `icd11_tm_concepts` | 1,132 WHO ICD-11 Chapter 26 / TM2 concepts (1,120 base + 12 curated target entries) | `PRIMARY KEY (code)` |
| `concept_mappings` | 1,403 harmonized crosswalks linking NAMASTE to TM2 and Biomedical MMS | `source_code`, `target_code`, `equivalence` |
| `mapping_verifications` | Human-in-the-loop expert review queue (`pending`, `under_review`, `approved`, `rejected`, `requires_revision`) | `idx_verifications_status_conf` |
| `mapping_verification_history` | Immutable status transition log for every mapping review/edit | `idx_ver_hist_vid` |
| `ai_chat_sessions` / `ai_chat_logs` / `ai_feedback` | User-isolated Local SLM chat threads, telemetry & helpfulness feedback | `idx_ai_chat_logs_user`, FK to `users` & `ai_chat_sessions` |
| `audit_logs` | Hash-chained (`prev_hash`, `entry_hash` SHA-256) compliance audit log | `idx_audit_logs_ts` |
| `sync_outbox` | SQLite->MongoDB reliable outbox queue (`pending`, `synced`, `failed`, retry backoff) | `UNIQUE(collection_name, doc_key)`, `idx_sync_outbox_status` |

## 3. Secondary Integration: MongoDB Synchronization (`backend/database.py` & `mongodb_service.py`)

- **Collections (`ayushbridge` / `ayushbridge_access_ai_db`):** `users`, `patients`, `mappings`, `chats`, `auditlogs`, `access_emails`, `ai_assistant_chats`.
- **Reliability mechanisms:** Deterministic `_id` keys + idempotent `replace_one(..., upsert=True)`, retry with exponential backoff, negative-cache cooldown on offline failures, `sync_outbox` persistence for failed writes, `flush_sync_outbox()`, and `reconcile_sqlite_to_mongodb()` (never mirroring `password_hash` or plaintext PII).

## 4. Backup & Point-in-Time Recovery

- Online snapshots created via `sqlite3.Connection.backup()` into `data/backups/` (`POST /api/v1/admin/backup/create`).
- Verified restoration via `POST /api/v1/admin/backup/restore` (`confirm=true`): validates `PRAGMA integrity_check == 'ok'` on the source snapshot, creates an automatic `pre_restore_safety_*.db` backup first, closes pooled connections, restores cleanly, and reloads `terminology_engine`.
