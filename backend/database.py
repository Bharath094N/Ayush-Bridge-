"""
MongoDB Atlas Database Connection & Health-Check Module for AYUSHBridge.

Connects to MongoDB Atlas using PyMongo and loads the connection URI from
the `MONGO_URI` environment variable via `python-dotenv`. Never hardcodes
credentials or exposes secrets.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from pymongo import ASCENDING, MongoClient
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import PyMongoError

logger = logging.getLogger("ayushbridge.mongodb")

# Load environment variables from the project root .env file
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=_PROJECT_ROOT / ".env")

DATABASE_NAME = os.getenv("MONGODB_DB_NAME", "ayushbridge")
_ATLAS_COOLDOWN_UNTIL = 0.0
_ATLAS_COOLDOWN_SECONDS = 30.0

REQUIRED_COLLECTIONS = (
    "users",
    "patients",
    "mappings",
    "chats",
    "auditlogs",
)

EXTENDED_COLLECTIONS = (
    "chat_messages",
    "user_activity",
    "saved_terminology",
    "ai_feedback",
    "recommendation_events",
)


def reset_atlas_cooldown() -> None:
    """Clear cached offline cooldown (used after recovery or in integration tests)."""
    global _ATLAS_COOLDOWN_UNTIL
    _ATLAS_COOLDOWN_UNTIL = 0.0


def _derive_doc_key(collection_name: str, document: Dict[str, Any]) -> str:
    """Compute deterministic idempotent `_id` key to prevent duplicate writes."""
    if document.get("_id") is not None:
        return str(document["_id"])
    for cand in ("id", "session_id", "source_code", "entry_hash", "abha_id"):
        if document.get(cand):
            return f"{collection_name}:{document[cand]}"
    return f"{collection_name}:{uuid.uuid4().hex}"


def _enqueue_sync_outbox(
    collection_name: str,
    doc_key: str,
    document: Dict[str, Any],
    status: str = "pending",
    error: Optional[str] = None,
    attempts: int = 0,
) -> None:
    """Persist pending/failed MongoDB sync records in SQLite `sync_outbox` for reliable retry."""
    try:
        from backend.data.healthcare_db import ensure_runtime_schema, get_db_connection

        ensure_runtime_schema()
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        backoff_sec = min(300, 2 ** min(attempts, 8)) if attempts > 0 else 0
        next_retry = (now_dt + timedelta(seconds=backoff_sec)).isoformat()
        synced_at = now_iso if status == "synced" else None

        con = get_db_connection()
        con.execute(
            """
            INSERT INTO sync_outbox
                (id, collection_name, doc_key, payload_json, status, attempts, last_error, next_retry_at, created_at, synced_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(collection_name, doc_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                status = excluded.status,
                attempts = excluded.attempts,
                last_error = excluded.last_error,
                next_retry_at = excluded.next_retry_at,
                synced_at = COALESCE(excluded.synced_at, sync_outbox.synced_at)
            """,
            (
                f"sync-{uuid.uuid4().hex[:12]}",
                collection_name,
                doc_key,
                json.dumps(document, default=str),
                status,
                attempts,
                (error or "")[:500] if error else None,
                next_retry,
                now_iso,
                synced_at,
            ),
        )
        con.commit()
    except Exception as exc:
        logger.warning("Failed to record sync_outbox entry (%s/%s): %s", collection_name, doc_key, exc)


def get_mongo_uri() -> str:
    """Return the configured MongoDB URI from MONGO_URI or MONGODB_URL."""
    raw_mongo_uri = os.getenv("MONGO_URI")
    if raw_mongo_uri is not None and not raw_mongo_uri.strip():
        raise ValueError(
            "MONGO_URI environment variable is not set. "
            "Add MONGO_URI to your .env file before connecting to MongoDB Atlas."
        )
    uri = (raw_mongo_uri or os.getenv("MONGODB_URL") or "").strip()
    if not uri:
        raise ValueError(
            "MONGO_URI environment variable is not set. "
            "Add MONGO_URI to your .env file before connecting to MongoDB Atlas."
        )
    return uri


@lru_cache(maxsize=4)
def _cached_mongo_client(uri: str, server_selection_timeout_ms: int = 5000) -> MongoClient:
    """Return a cached, pooled PyMongo MongoClient for the given URI."""
    return MongoClient(
        uri,
        serverSelectionTimeoutMS=server_selection_timeout_ms,
        connectTimeoutMS=server_selection_timeout_ms,
        socketTimeoutMS=max(server_selection_timeout_ms, 2000),
        appname="AYUSHBridge",
    )


def get_mongo_client(server_selection_timeout_ms: int = 5000) -> MongoClient:
    """Return a PyMongo MongoClient configured from MONGO_URI / MONGODB_URL."""
    uri = get_mongo_uri()
    return _cached_mongo_client(uri, server_selection_timeout_ms=server_selection_timeout_ms)


def get_database(db_name: str = DATABASE_NAME) -> Database:
    """Return the PyMongo Database handle."""
    client = get_mongo_client()
    return client[db_name]


def get_collection(name: str, db_name: str = DATABASE_NAME) -> Collection:
    """Return a specific collection handle."""
    return get_database(db_name=db_name)[name]


def mirror_document_to_atlas(
    collection_name: str,
    document: Dict[str, object],
    db_name: str = DATABASE_NAME,
    max_retries: int = 2,
) -> bool:
    """
    Idempotently upsert a document into MongoDB Atlas if configured and reachable.
    Retries transient failures with exponential backoff and queues failed writes in
    SQLite `sync_outbox` so zero sync failures are silently discarded.
    """
    global _ATLAS_COOLDOWN_UNTIL
    doc_copy = dict(document)
    doc_key = _derive_doc_key(collection_name, doc_copy)
    doc_copy["_id"] = doc_key
    doc_copy.setdefault("_synced_at", datetime.now(timezone.utc).isoformat())

    uri = (os.getenv("MONGO_URI") or os.getenv("MONGODB_URL") or "").strip()
    if not uri:
        _enqueue_sync_outbox(collection_name, doc_key, doc_copy, status="pending", error="MONGO_URI not configured", attempts=0)
        return False

    now = time.monotonic()
    if now < _ATLAS_COOLDOWN_UNTIL:
        _enqueue_sync_outbox(collection_name, doc_key, doc_copy, status="failed", error="MongoDB cooldown active", attempts=1)
        return False

    last_err = ""
    for attempt in range(max_retries):
        try:
            client = _cached_mongo_client(uri, server_selection_timeout_ms=1000)
            client[db_name][collection_name].replace_one({"_id": doc_key}, doc_copy, upsert=True)
            _enqueue_sync_outbox(collection_name, doc_key, doc_copy, status="synced", error=None, attempts=attempt + 1)
            return True
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            logger.warning("MongoDB mirror attempt %d failed for %s/%s: %s", attempt + 1, collection_name, doc_key, last_err)
            if attempt + 1 < max_retries:
                time.sleep(0.05 * (2 ** attempt))

    _ATLAS_COOLDOWN_UNTIL = time.monotonic() + _ATLAS_COOLDOWN_SECONDS
    _enqueue_sync_outbox(collection_name, doc_key, doc_copy, status="failed", error=last_err, attempts=max_retries)
    return False


def flush_sync_outbox(db_name: str = DATABASE_NAME, max_items: int = 50, force: bool = False) -> Dict[str, Any]:
    """Retry pending/failed MongoDB outbox records honoring exponential backoff unless force=True."""
    from backend.data.healthcare_db import ensure_runtime_schema, get_db_connection

    ensure_runtime_schema()
    uri = (os.getenv("MONGO_URI") or os.getenv("MONGODB_URL") or "").strip()
    if not uri:
        return {"status": "unconfigured", "synced": 0, "failed": 0, "error": "MONGO_URI is not set"}

    con = get_db_connection()
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    if force:
        rows = con.execute(
            "SELECT id, collection_name, doc_key, payload_json, attempts FROM sync_outbox WHERE status IN ('pending', 'failed') ORDER BY created_at ASC LIMIT ?",
            (max_items,),
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT id, collection_name, doc_key, payload_json, attempts FROM sync_outbox WHERE status IN ('pending', 'failed') AND (next_retry_at IS NULL OR next_retry_at <= ?) ORDER BY created_at ASC LIMIT ?",
            (now_iso, max_items),
        ).fetchall()

    synced = 0
    failed = 0
    last_error = None
    client: Optional[MongoClient] = None
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=2000, connectTimeoutMS=2000, appname="AYUSHBridge-Sync")
        client.admin.command("ping")
        db = client[db_name]
        for row_id, col_name, doc_key, payload_json, attempts in rows:
            try:
                doc = json.loads(payload_json)
                doc["_id"] = doc_key
                doc["_synced_at"] = now_iso
                db[col_name].replace_one({"_id": doc_key}, doc, upsert=True)
                con.execute(
                    "UPDATE sync_outbox SET status = 'synced', attempts = ?, last_error = NULL, synced_at = ? WHERE id = ?",
                    (int(attempts or 0) + 1, now_iso, row_id),
                )
                synced += 1
            except Exception as exc:
                err_str = f"{type(exc).__name__}: {exc}"
                last_error = err_str
                next_att = int(attempts or 0) + 1
                next_retry = (now_dt + timedelta(seconds=min(300, 2 ** min(next_att, 8)))).isoformat()
                con.execute(
                    "UPDATE sync_outbox SET status = 'failed', attempts = ?, last_error = ?, next_retry_at = ? WHERE id = ?",
                    (next_att, err_str[:500], next_retry, row_id),
                )
                failed += 1
        con.commit()
    except Exception as exc:
        last_error = f"{type(exc).__name__}: {exc}"
        logger.warning("MongoDB outbox flush failed: %s", last_error)
        return {"status": "error", "synced": synced, "failed": len(rows) - synced, "error": last_error}
    finally:
        if client is not None:
            client.close()

    return {"status": "ok", "synced": synced, "failed": failed, "error": last_error}


def reconcile_sqlite_to_mongodb(db_name: str = DATABASE_NAME, limit_per_table: int = 200) -> Dict[str, Any]:
    """
    Idempotently reconcile core SQLite tables (`users`, `patients`, `mappings`, `auditlogs`)
    into MongoDB and flush pending outbox entries. Never exposes password hashes or plaintext PII.
    """
    from backend.data.healthcare_db import ensure_runtime_schema, get_db_connection

    ensure_runtime_schema()
    reset_atlas_cooldown()
    uri = (os.getenv("MONGO_URI") or os.getenv("MONGODB_URL") or "").strip()
    if not uri:
        return {"status": "unconfigured", "connected": False, "synced": {}, "error": "MONGO_URI is not set"}

    con = get_db_connection()
    now_iso = datetime.now(timezone.utc).isoformat()
    counts: Dict[str, int] = {"users": 0, "patients": 0, "mappings": 0, "auditlogs": 0}
    client: Optional[MongoClient] = None
    try:
        prepare_collections(db_name=db_name)
        client = MongoClient(uri, serverSelectionTimeoutMS=3000, connectTimeoutMS=3000, appname="AYUSHBridge-Reconcile")
        db = client[db_name]

        for u in con.execute(
            "SELECT id, tenant_id, username, email, full_name, role, hospital_name, is_active, created_at FROM users LIMIT ?",
            (limit_per_table,),
        ).fetchall():
            doc_id = f"users:{u[0]}"
            db["users"].replace_one(
                {"_id": doc_id},
                {
                    "_id": doc_id,
                    "id": u[0],
                    "tenant_id": u[1],
                    "username": u[2],
                    "email": u[3],
                    "full_name": u[4],
                    "role": u[5],
                    "hospital_name": u[6],
                    "is_active": bool(u[7]),
                    "created_at": u[8],
                    "_synced_at": now_iso,
                },
                upsert=True,
            )
            counts["users"] += 1

        for p in con.execute(
            "SELECT id, tenant_id, abha_id, name, age, gender, blood_group, created_at FROM patients LIMIT ?",
            (limit_per_table,),
        ).fetchall():
            doc_id = f"patients:{p[0]}"
            db["patients"].replace_one(
                {"_id": doc_id},
                {
                    "_id": doc_id,
                    "id": p[0],
                    "tenant_id": p[1],
                    "abha_id": p[2],  # Encrypted at rest via AES-256-GCM
                    "name": p[3],
                    "age": p[4],
                    "gender": p[5],
                    "blood_group": p[6],
                    "created_at": p[7],
                    "_synced_at": now_iso,
                },
                upsert=True,
            )
            counts["patients"] += 1

        for m in con.execute(
            "SELECT id, system_type, source_code, source_display, target_code, target_display, equivalence, confidence FROM concept_mappings LIMIT ?",
            (limit_per_table,),
        ).fetchall():
            doc_id = f"mappings:{m[2]}->{m[4]}"
            db["mappings"].replace_one(
                {"_id": doc_id},
                {
                    "_id": doc_id,
                    "mapping_id": m[0],
                    "system_type": m[1],
                    "source_code": m[2],
                    "source_display": m[3],
                    "target_code": m[4],
                    "target_display": m[5],
                    "equivalence": m[6],
                    "confidence": m[7],
                    "_synced_at": now_iso,
                },
                upsert=True,
            )
            counts["mappings"] += 1

        for a in con.execute(
            "SELECT id, tenant_id, timestamp, user_id, user_name, user_role, action, details, entity_type, entity_id, entry_hash FROM audit_logs ORDER BY id DESC LIMIT ?",
            (limit_per_table,),
        ).fetchall():
            doc_id = f"auditlogs:{a[0]}"
            db["auditlogs"].replace_one(
                {"_id": doc_id},
                {
                    "_id": doc_id,
                    "id": a[0],
                    "tenant_id": a[1],
                    "timestamp": a[2],
                    "user_id": a[3],
                    "user_name": a[4],
                    "user_role": a[5],
                    "action": a[6],
                    "details": a[7],
                    "entity_type": a[8],
                    "entity_id": a[9],
                    "entry_hash": a[10],
                    "_synced_at": now_iso,
                },
                upsert=True,
            )
            counts["auditlogs"] += 1

        outbox_res = flush_sync_outbox(db_name=db_name, max_items=100, force=True)
        return {
            "status": "success",
            "connected": True,
            "database": db_name,
            "reconciled": counts,
            "outbox_flushed": outbox_res,
        }
    except Exception as exc:
        logger.warning("SQLite->MongoDB reconciliation failed: %s", exc)
        return {
            "status": "error",
            "connected": False,
            "database": db_name,
            "reconciled": counts,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        if client is not None:
            client.close()


def get_sync_status() -> Dict[str, Any]:
    """Return SQLite->MongoDB synchronization queue status and recent failures."""
    from backend.data.healthcare_db import ensure_runtime_schema, get_db_connection

    ensure_runtime_schema()
    con = get_db_connection()
    rows = con.execute("SELECT status, COUNT(*) FROM sync_outbox GROUP BY status").fetchall()
    by_status = {r[0]: r[1] for r in rows}
    recent_failures = [
        {"collection": r[0], "doc_key": r[1], "attempts": r[2], "last_error": r[3], "next_retry_at": r[4]}
        for r in con.execute(
            "SELECT collection_name, doc_key, attempts, last_error, next_retry_at FROM sync_outbox WHERE status = 'failed' ORDER BY created_at DESC LIMIT 10"
        ).fetchall()
    ]
    return {
        "pending": by_status.get("pending", 0),
        "synced": by_status.get("synced", 0),
        "failed": by_status.get("failed", 0),
        "recent_failures": recent_failures,
        "health": check_mongodb_health(timeout_ms=1200),
    }


def get_collections(db_name: str = DATABASE_NAME) -> Dict[str, Collection]:
    """Return a dictionary of all prepared AYUSHBridge MongoDB collections."""
    db = get_database(db_name=db_name)
    return {name: db[name] for name in REQUIRED_COLLECTIONS}


def prepare_collections(db_name: str = DATABASE_NAME) -> Dict[str, object]:
    """
    Ensure the required collections (`users`, `patients`, `mappings`, `chats`,
    `auditlogs`) exist in the `ayushbridge` database and create key indexes.
    """
    db = get_database(db_name=db_name)
    existing = set(db.list_collection_names())
    created = []

    for name in REQUIRED_COLLECTIONS:
        if name not in existing:
            db.create_collection(name)
            created.append(name)

    # Idempotent indexes for core collections
    db["users"].create_index([("email", ASCENDING)], name="idx_users_email")
    db["patients"].create_index([("abha_id", ASCENDING)], name="idx_patients_abha_id")
    db["mappings"].create_index([("source_code", ASCENDING)], name="idx_mappings_source_code")
    db["chats"].create_index([("session_id", ASCENDING)], name="idx_chats_session_id")
    db["auditlogs"].create_index([("timestamp", ASCENDING)], name="idx_auditlogs_timestamp")

    return {
        "database": db_name,
        "collections": list(REQUIRED_COLLECTIONS),
        "newly_created": created,
        "all_collections": sorted(db.list_collection_names()),
    }


def check_mongodb_health(timeout_ms: int = 3000) -> Dict[str, object]:
    """
    Verify MongoDB Atlas connectivity via `admin.command('ping')` and inspect
    prepared collections in `ayushbridge`. Never exposes `MONGO_URI` or secrets.
    """
    uri = (os.getenv("MONGO_URI") or "").strip()
    if not uri:
        return {
            "status": "unconfigured",
            "connected": False,
            "database": DATABASE_NAME,
            "collections_prepared": list(REQUIRED_COLLECTIONS),
            "error": "MONGO_URI environment variable is not set.",
        }

    client: Optional[MongoClient] = None
    try:
        client = MongoClient(
            uri,
            serverSelectionTimeoutMS=timeout_ms,
            appname="AYUSHBridge-HealthCheck",
        )
        ping_result = client.admin.command("ping")
        db = client[DATABASE_NAME]
        existing_collections = sorted(db.list_collection_names())
        missing_collections = [c for c in REQUIRED_COLLECTIONS if c not in existing_collections]

        return {
            "status": "healthy" if ping_result.get("ok") == 1 else "degraded",
            "connected": bool(ping_result.get("ok") == 1),
            "database": DATABASE_NAME,
            "collections_prepared": list(REQUIRED_COLLECTIONS),
            "existing_collections": existing_collections,
            "missing_collections": missing_collections,
        }
    except PyMongoError as exc:
        return {
            "status": "unhealthy",
            "connected": False,
            "database": DATABASE_NAME,
            "collections_prepared": list(REQUIRED_COLLECTIONS),
            "error": f"{type(exc).__name__}: {exc}",
        }
    except Exception as exc:
        return {
            "status": "unhealthy",
            "connected": False,
            "database": DATABASE_NAME,
            "collections_prepared": list(REQUIRED_COLLECTIONS),
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    import json

    print("Running AYUSHBridge MongoDB Atlas Health Check...")
    print(json.dumps(check_mongodb_health(), indent=2))
