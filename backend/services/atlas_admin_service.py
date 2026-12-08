"""
MongoDB Atlas Service Layer for AYUSHBridge Admin Portal & Cross-Collection Sync.

Targets the `ayushbridge` MongoDB Atlas database (`users`, `patients`, `mappings`,
`chats`, `auditlogs`) via `backend.database`, enforcing:
- Zero password_hash or secret exposure.
- Graceful fallback to SQLite when offline (e.g. sandboxed test runs).
- Idempotent syncing from SQLite seed/operational rows into Atlas collections.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from typing import Any, Dict, Optional

from pymongo import DESCENDING, ASCENDING

from backend.data.healthcare_db import DB_PATH
from backend.database import DATABASE_NAME, get_mongo_client, mirror_document_to_atlas
from backend.services.crypto_vault import mask_sensitive_pii

_ATLAS_COOLDOWN_SECONDS = 30.0
_atlas_cooldown_until = 0.0


def _atlas_available(timeout_ms: int = 900) -> Optional[Any]:
    """
    Return `ayushbridge` PyMongo Database if `MONGO_URI` is configured & reachable, else None.
    Uses a short negative-cache cooldown when unreachable so admin endpoints fall back
    to SQLite immediately instead of stalling every request.
    """
    global _atlas_cooldown_until
    if not (os.getenv("MONGO_URI") or "").strip():
        return None
    if time.monotonic() < _atlas_cooldown_until:
        return None
    try:
        client = get_mongo_client(server_selection_timeout_ms=timeout_ms)
        client.admin.command("ping")
        return client[DATABASE_NAME]
    except Exception:
        _atlas_cooldown_until = time.monotonic() + _ATLAS_COOLDOWN_SECONDS
        return None


def sync_sqlite_to_atlas(force: bool = False) -> Dict[str, Any]:
    """
    Ensure MongoDB Atlas `ayushbridge` collections (`users`, `patients`, `mappings`,
    `chats`, `auditlogs`) are populated from existing SQLite project data if empty
    (or when `force=True`). Never writes `password_hash` or raw secrets.
    """
    db = _atlas_available()
    if db is None:
        return {"synced": False, "reason": "MongoDB Atlas unavailable or unconfigured"}

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    summary: Dict[str, int] = {}

    try:
        # 1. Users (never copy password_hash)
        if force or db["users"].count_documents({}) == 0:
            u_rows = cur.execute(
                """
                SELECT u.id, u.tenant_id, u.username, u.email, u.full_name, u.role,
                       u.hospital_name, u.registration_id, u.is_active, u.created_at,
                       t.name as tenant_name
                FROM users u
                LEFT JOIN tenants t ON u.tenant_id = t.id
                """
            ).fetchall()
            synced_u = 0
            for r in u_rows:
                c_cnt = cur.execute("SELECT COUNT(*) FROM consultations WHERE practitioner_id = ?", (r[0],)).fetchone()[0]
                chat_cnt = cur.execute("SELECT COUNT(*) FROM ai_chat_logs WHERE user_id = ?", (r[0],)).fetchone()[0]
                db["users"].update_one(
                    {"id": r[0]},
                    {
                        "$set": {
                            "id": r[0],
                            "tenant_id": r[1],
                            "username": r[2],
                            "email": r[3],
                            "full_name": r[4],
                            "role": r[5],
                            "hospital_name": r[6],
                            "registration_id": r[7],
                            "is_active": bool(r[8]),
                            "created_at": r[9],
                            "tenant_name": r[10] or "Community Sandbox",
                            "consultation_count": c_cnt,
                            "chat_count": chat_cnt,
                        }
                    },
                    upsert=True,
                )
                synced_u += 1
            summary["users"] = synced_u

        # 2. Patients (store masked ABHA & phone for safe admin browsing)
        if force or db["patients"].count_documents({}) == 0:
            p_rows = cur.execute(
                """
                SELECT p.id, p.tenant_id, p.abha_id, p.name, p.age, p.gender,
                       p.blood_group, p.contact, p.address, p.created_at
                FROM patients p
                """
            ).fetchall()
            synced_p = 0
            for r in p_rows:
                c_cnt = cur.execute("SELECT COUNT(*) FROM consultations WHERE patient_id = ?", (r[0],)).fetchone()[0]
                db["patients"].update_one(
                    {"id": r[0]},
                    {
                        "$set": {
                            "id": r[0],
                            "tenant_id": r[1],
                            "abha_id_masked": mask_sensitive_pii(r[2] or "", "abha"),
                            "name": r[3],
                            "age": r[4],
                            "gender": r[5],
                            "blood_group": r[6] or "Not Specified",
                            "contact_masked": mask_sensitive_pii(r[7] or "", "phone"),
                            "address_masked": (r[8][:12] + "...") if r[8] else "Confidential",
                            "created_at": r[9],
                            "consultation_count": c_cnt,
                            "status": "Active",
                        }
                    },
                    upsert=True,
                )
                synced_p += 1
            summary["patients"] = synced_p

        # 3. Mappings (`mapping_verifications` + `concept_mappings` summary)
        if force or db["mappings"].count_documents({}) == 0:
            m_rows = cur.execute(
                """
                SELECT id, mapping_id, system_type, source_code, source_display, native_script,
                       target_code, target_display, biomedical_code, biomedical_display,
                       status, ai_confidence, match_strategy, explainability,
                       reviewer_name, review_date, comments
                FROM mapping_verifications
                """
            ).fetchall()
            synced_m = 0
            for r in m_rows:
                db["mappings"].update_one(
                    {"id": r[0]},
                    {
                        "$set": {
                            "id": r[0],
                            "mapping_id": r[1],
                            "system_type": r[2],
                            "source_code": r[3],
                            "source_display": r[4],
                            "native_script": r[5],
                            "target_code": r[6],
                            "target_display": r[7],
                            "biomedical_code": r[8],
                            "biomedical_display": r[9],
                            "status": r[10],
                            "ai_confidence": round(float(r[11] or 0.0), 3),
                            "match_strategy": r[12],
                            "explainability": r[13],
                            "reviewer_name": r[14],
                            "review_date": r[15],
                            "comments": r[16],
                        }
                    },
                    upsert=True,
                )
                synced_m += 1
            summary["mappings"] = synced_m

        # 4. Chats (`ai_chat_logs`)
        if force or db["chats"].count_documents({}) == 0:
            c_rows = cur.execute(
                """
                SELECT l.id, l.user_id, u.full_name, u.role, l.session_id, l.question, l.response,
                       l.retrieved_concepts, l.retrieved_codes, l.response_status, l.response_time_ms, l.created_at
                FROM ai_chat_logs l
                LEFT JOIN users u ON l.user_id = u.id
                """
            ).fetchall()
            synced_c = 0
            for r in c_rows:
                try:
                    concepts = json.loads(r[7]) if r[7] else []
                except Exception:
                    concepts = [r[7]] if r[7] else []
                try:
                    codes = json.loads(r[8]) if r[8] else []
                except Exception:
                    codes = [r[8]] if r[8] else []
                db["chats"].update_one(
                    {"id": r[0]},
                    {
                        "$set": {
                            "id": r[0],
                            "user_id": r[1],
                            "user_name": r[2] or "Healthcare User",
                            "user_role": r[3] or "ayush_practitioner",
                            "session_id": r[4] or "default",
                            "question": r[5],
                            "response": r[6],
                            "retrieved_concepts": concepts,
                            "retrieved_codes": codes,
                            "response_status": r[9],
                            "response_time_ms": r[10],
                            "created_at": r[11],
                        }
                    },
                    upsert=True,
                )
                synced_c += 1
            summary["chats"] = synced_c

        # 5. Audit Logs (`audit_logs`)
        if force or db["auditlogs"].count_documents({}) == 0:
            a_rows = cur.execute(
                """
                SELECT id, tenant_id, timestamp, user_id, user_name, user_role, action, details, entity_type, entity_id
                FROM audit_logs
                ORDER BY id DESC LIMIT 1000
                """
            ).fetchall()
            synced_a = 0
            for r in a_rows:
                db["auditlogs"].update_one(
                    {"id": r[0]},
                    {
                        "$set": {
                            "id": r[0],
                            "tenant_id": r[1],
                            "timestamp": r[2],
                            "user_id": r[3],
                            "user_name": r[4],
                            "user_role": r[5],
                            "action": r[6],
                            "details": r[7],
                            "entity_type": r[8],
                            "entity_id": r[9],
                        }
                    },
                    upsert=True,
                )
                synced_a += 1
            summary["auditlogs"] = synced_a
    finally:
        con.close()

    return {"synced": True, "database": DATABASE_NAME, "counts": summary}


def sync_user_to_atlas(user_doc: Dict[str, Any]) -> None:
    """Upsert sanitized user profile document (without password_hash) into MongoDB Atlas."""
    db = _atlas_available()
    if db is None or not user_doc.get("id"):
        return
    clean_doc = {k: v for k, v in user_doc.items() if k != "password_hash"}
    try:
        db["users"].update_one({"id": clean_doc["id"]}, {"$set": clean_doc}, upsert=True)
    except Exception:
        pass


def delete_user_from_atlas(user_id: str) -> None:
    db = _atlas_available()
    if db is None:
        return
    try:
        db["users"].delete_one({"id": user_id})
    except Exception:
        pass


def sync_mapping_review_to_atlas(
    mapping_id: int,
    status_val: str,
    reviewer_name: str,
    comments: str,
    review_date: str,
) -> None:
    db = _atlas_available()
    if db is None:
        return
    try:
        db["mappings"].update_one(
            {"id": mapping_id},
            {
                "$set": {
                    "status": status_val,
                    "reviewer_name": reviewer_name,
                    "comments": comments,
                    "review_date": review_date,
                }
            },
        )
    except Exception:
        pass


def sync_auditlog_to_atlas(doc: Dict[str, Any]) -> None:
    mirror_document_to_atlas("auditlogs", doc, db_name=DATABASE_NAME)


def list_atlas_users(
    search: Optional[str] = None,
    role: Optional[str] = None,
    is_active: Optional[bool] = None,
    page: int = 1,
    page_size: int = 20,
) -> Optional[Dict[str, Any]]:
    """Query paginated users from MongoDB Atlas `ayushbridge.users`, excluding password_hash."""
    db = _atlas_available()
    if db is None:
        return None
    if db["users"].count_documents({}) == 0:
        sync_sqlite_to_atlas()

    query: Dict[str, Any] = {}
    if search and search.strip():
        regex = {"$regex": re.escape(search.strip()), "$options": "i"}
        query["$or"] = [
            {"username": regex},
            {"email": regex},
            {"full_name": regex},
            {"hospital_name": regex},
        ]
    if role and role.strip() and role.strip().lower() != "all":
        query["role"] = role.strip()
    if is_active is not None:
        query["is_active"] = bool(is_active)

    total = db["users"].count_documents(query)
    skip = (page - 1) * page_size
    docs = list(
        db["users"]
        .find(query, {"_id": 0, "password_hash": 0})
        .sort("created_at", DESCENDING)
        .skip(skip)
        .limit(page_size)
    )
    return {
        "status": "success",
        "source": "mongodb_atlas",
        "total": total,
        "page": page,
        "page_size": page_size,
        "users": docs,
    }


def list_atlas_mappings(
    search: Optional[str] = None,
    system: Optional[str] = None,
    status_filter: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
) -> Optional[Dict[str, Any]]:
    db = _atlas_available()
    if db is None:
        return None
    if db["mappings"].count_documents({}) == 0:
        sync_sqlite_to_atlas()

    query: Dict[str, Any] = {}
    if system and system.strip() and system.strip().lower() != "all":
        query["system_type"] = {"$regex": f"^{re.escape(system.strip())}$", "$options": "i"}
    if status_filter and status_filter.strip() and status_filter.strip().lower() != "all":
        query["status"] = {"$regex": f"^{re.escape(status_filter.strip())}$", "$options": "i"}
    if search and search.strip():
        regex = {"$regex": re.escape(search.strip()), "$options": "i"}
        query["$or"] = [
            {"source_code": regex},
            {"source_display": regex},
            {"target_code": regex},
            {"target_display": regex},
        ]

    total = db["mappings"].count_documents(query)
    skip = (page - 1) * page_size
    docs = list(db["mappings"].find(query, {"_id": 0}).sort("id", ASCENDING).skip(skip).limit(page_size))
    return {
        "status": "success",
        "source": "mongodb_atlas",
        "total": total,
        "page": page,
        "page_size": page_size,
        "mappings": docs,
    }


def list_atlas_chats(
    user_id: Optional[str] = None,
    status_filter: Optional[str] = None,
    search: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> Optional[Dict[str, Any]]:
    db = _atlas_available()
    if db is None:
        return None
    if db["chats"].count_documents({}) == 0:
        sync_sqlite_to_atlas()

    query: Dict[str, Any] = {}
    if user_id and user_id.strip():
        query["user_id"] = user_id.strip()
    if status_filter and status_filter.strip():
        query["response_status"] = status_filter.strip()
    if search and search.strip():
        regex = {"$regex": re.escape(search.strip()), "$options": "i"}
        query["$or"] = [{"question": regex}, {"response": regex}, {"user_id": regex}]

    total = db["chats"].count_documents(query)
    skip = (page - 1) * page_size
    docs = list(db["chats"].find(query, {"_id": 0}).sort("created_at", DESCENDING).skip(skip).limit(page_size))
    return {
        "status": "success",
        "source": "mongodb_atlas",
        "total": total,
        "page": page,
        "page_size": page_size,
        "logs": docs,
    }


def list_atlas_auditlogs(
    action: Optional[str] = None,
    user_id: Optional[str] = None,
    search: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
) -> Optional[Dict[str, Any]]:
    db = _atlas_available()
    if db is None:
        return None
    if db["auditlogs"].count_documents({}) == 0:
        sync_sqlite_to_atlas()

    query: Dict[str, Any] = {}
    if action and action.strip():
        query["action"] = action.strip()
    if user_id and user_id.strip():
        query["user_id"] = user_id.strip()
    if search and search.strip():
        regex = {"$regex": re.escape(search.strip()), "$options": "i"}
        query["$or"] = [
            {"details": regex},
            {"user_name": regex},
            {"action": regex},
            {"user_id": regex},
            {"entity_type": regex},
        ]

    total = db["auditlogs"].count_documents(query)
    skip = (page - 1) * page_size
    docs = list(db["auditlogs"].find(query, {"_id": 0}).sort("timestamp", DESCENDING).skip(skip).limit(page_size))
    return {
        "status": "success",
        "source": "mongodb_atlas",
        "total": total,
        "page": page,
        "page_size": page_size,
        "logs": docs,
    }
