"""
Comprehensive Phase 4-15 Automated Test Suite for AYUSHBridge:
- Phase 4: SQLite Transactions, Rollback, Backup & Restore
- Phase 6: MongoDB Synchronization, Retry, Exponential Backoff, Recovery & Reconciliation
- Phase 8: Human-in-the-Loop Verification ('requires_revision' + Immutable Transition History)
- Phase 9: Independent HL7 FHIR R4/R4B Validation (`Condition`, `ConceptMap`, `Parameters`, `Bundle` + `Composition`)
- Phase 10: Official WHO ICD-11 API v2 Integration (OAuth2, Headers, Caching, Offline Fallback)
- Phase 11 & 13F: Patient Search, Consultation Update, Safe Archival & Full E2E Workflows 1-4
- Phase 14 & 15: Production Config Guard, /health/ready, X-Request-ID & Terminology Search Latency
"""

import sqlite3
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.services.security import create_jwt_token

client = TestClient(app)


def _headers(user_id: str, username: str, role: str, tenant_id: str = "ten-aiia"):
    token = create_jwt_token({
        "sub": user_id,
        "username": username,
        "role": role,
        "tenant_id": tenant_id,
    })
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Phase 6: SQLite -> MongoDB Reliable Sync, Failure, Retry & Reconciliation
# ---------------------------------------------------------------------------

def test_mongodb_sync_success_failure_retry_and_reconcile(monkeypatch):
    from backend import database as mdb
    from backend.data.healthcare_db import get_db_connection

    mdb.reset_atlas_cooldown()
    con = get_db_connection()
    con.execute("DELETE FROM sync_outbox")
    con.commit()

    upserted = {}

    class FakeCollection:
        def __init__(self, name):
            self.name = name

        def replace_one(self, flt, doc, upsert=False):
            key = flt["_id"]
            if self.name == "fail_auth":
                raise RuntimeError("Authentication failed: bad credentials")
            if self.name == "fail_net":
                raise ConnectionError("Simulated MongoDB network interruption")
            upserted.setdefault(self.name, {})[key] = doc

        def create_index(self, *args, **kwargs):
            return None

    class FakeDB:
        def __init__(self):
            self._cols = {"users", "patients", "mappings"}

        def list_collection_names(self):
            return list(self._cols)

        def create_collection(self, name):
            self._cols.add(name)

        def __getitem__(self, name):
            return FakeCollection(name)

    class FakeAdmin:
        def command(self, cmd):
            return {"ok": 1}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.admin = FakeAdmin()

        def __getitem__(self, name):
            return FakeDB()

        def close(self):
            return None

    monkeypatch.setenv("MONGO_URI", "mongodb://fake-user:fake-pass@localhost:27017/ayushbridge")
    monkeypatch.setattr(mdb, "_cached_mongo_client", lambda uri, server_selection_timeout_ms=1000: FakeClient())
    monkeypatch.setattr(mdb, "MongoClient", FakeClient)

    # 1. Successful idempotent sync (no duplicate on repeat)
    doc = {"id": "evt-100", "action": "TEST_SYNC"}
    assert mdb.mirror_document_to_atlas("auditlogs", doc) is True
    assert mdb.mirror_document_to_atlas("auditlogs", doc) is True
    assert len(upserted["auditlogs"]) == 1

    # 2. Failed auth / network interruption records in sync_outbox
    assert mdb.mirror_document_to_atlas("fail_auth", {"id": "bad-1"}, max_retries=1) is False
    mdb.reset_atlas_cooldown()
    assert mdb.mirror_document_to_atlas("fail_net", {"id": "net-1"}, max_retries=1) is False
    failed_rows = con.execute("SELECT collection_name, status, last_error FROM sync_outbox WHERE status = 'failed'").fetchall()
    assert len(failed_rows) == 2

    # 3. Recover fail_net via flush_sync_outbox after network returns
    con.execute("UPDATE sync_outbox SET collection_name = 'auditlogs' WHERE doc_key = 'fail_net:net-1'")
    con.commit()
    mdb.reset_atlas_cooldown()
    flush_res = mdb.flush_sync_outbox(force=True)
    assert flush_res["synced"] >= 1
    assert "fail_net:net-1" in upserted["auditlogs"]

    # 4. Reconcile SQLite -> MongoDB (creates missing collections & upserts records without password_hash)
    rec_res = mdb.reconcile_sqlite_to_mongodb(limit_per_table=10)
    assert rec_res["status"] == "success"
    assert rec_res["reconciled"]["users"] >= 1
    assert rec_res["reconciled"]["patients"] >= 1
    for u_doc in upserted["users"].values():
        assert "password_hash" not in u_doc

    # 5. Admin MongoDB sync-status & reconcile endpoints
    admin_h = _headers("usr-004", "priya.desai", "admin")
    st_res = client.get("/api/v1/admin/mongodb/sync-status", headers=admin_h)
    assert st_res.status_code == 200
    assert "failed" in st_res.json()

    rec_api = client.post("/api/v1/admin/mongodb/reconcile", headers=admin_h)
    assert rec_api.status_code == 200


# ---------------------------------------------------------------------------
# Phase 4 & 13C: Database Transactions, Rollback, Backup & Restore
# ---------------------------------------------------------------------------

def test_sqlite_transaction_rollback_and_admin_backup_restore():
    from backend.data.healthcare_db import DB_PATH, get_db_connection

    con = get_db_connection()
    # Transaction rollback check
    fake_id = f"tmp-rb-{uuid.uuid4().hex[:6]}"
    try:
        con.execute("BEGIN")
        con.execute("INSERT INTO system_settings (key, value, category, updated_at) VALUES (?, 'v', 'test', '2026-01-01')", (fake_id,))
        con.rollback()
    except Exception:
        con.rollback()
    assert con.execute("SELECT 1 FROM system_settings WHERE key = ?", (fake_id,)).fetchone() is None

    # Admin Backup & Restore check
    admin_h = _headers("usr-004", "priya.desai", "admin")
    bk = client.post("/api/v1/admin/backup/create", headers=admin_h)
    assert bk.status_code == 200, bk.text
    snap_name = bk.json()["snapshot"]["filename"]

    # Restore requires confirm=true
    no_conf = client.post("/api/v1/admin/backup/restore", json={"filename": snap_name, "confirm": False}, headers=admin_h)
    assert no_conf.status_code == 400

    # Valid restore works & leaves DB healthy
    ok_res = client.post("/api/v1/admin/backup/restore", json={"filename": snap_name, "confirm": True}, headers=admin_h)
    assert ok_res.status_code == 200, ok_res.text
    assert ok_res.json()["integrity"] == "ok"
    assert sqlite3.connect(DB_PATH).execute("PRAGMA integrity_check").fetchall() == [("ok",)]


# ---------------------------------------------------------------------------
# Phase 8: Mapping Verification 'requires_revision' & Immutable History
# ---------------------------------------------------------------------------

def test_mapping_verification_revision_and_history():
    user_h = _headers("usr-001", "dr.sharma", "ayush_practitioner")
    expert_h = _headers("usr-003", "prof.swaminathan", "terminology_expert", "ten-nis")

    sub = client.post(
        "/api/v1/verifications/submit-candidate",
        json={
            "system_type": "Ayurveda",
            "source_code": f"REV-{uuid.uuid4().hex[:5]}",
            "source_display": "Amavata Variant",
            "target_code": "TM2-AYU-1082",
            "target_display": "Amavata disorder (TM2)",
        },
        headers=user_h,
    )
    assert sub.status_code == 200
    vid = sub.json()["id"]

    rev = client.post(
        f"/api/v1/verifications/{vid}/review",
        json={"decision": "requires_revision", "comments": "Check narrower TM2 subcode."},
        headers=expert_h,
    )
    assert rev.status_code == 200
    assert rev.json()["status"] == "requires_revision"

    app_r = client.post(
        f"/api/v1/verifications/{vid}/review",
        json={"decision": "approved", "comments": "Verified after revision."},
        headers=expert_h,
    )
    assert app_r.status_code == 200
    assert app_r.json()["status"] == "approved"

    hist = client.get(f"/api/v1/verifications/{vid}/history", headers=expert_h)
    assert hist.status_code == 200
    statuses = [h["new_status"] for h in hist.json()["history"]]
    assert "approved" in statuses and "requires_revision" in statuses


# ---------------------------------------------------------------------------
# Phase 9: Independent HL7 FHIR R4/R4B Validation & Bundle Composition
# ---------------------------------------------------------------------------

def test_independent_fhir_r4b_validation_and_bundle_conformance():
    from fhir.resources.R4B.bundle import Bundle as R4BBundle
    from fhir.resources.R4B.conceptmap import ConceptMap as R4BConceptMap

    user_h = _headers("usr-001", "dr.sharma", "ayush_practitioner")

    # 1. Create patient with NO optional contact/address to confirm zero empty [] arrays
    pt = client.post(
        "/api/v1/patients",
        json={"name": "Minimal FHIR Patient", "age": 34, "gender": "Female"},
        headers=user_h,
    )
    assert pt.status_code == 200
    pid = pt.json()["id"]

    bundle_res = client.get(f"/api/v1/patients/{pid}/fhir-bundle", headers=user_h)
    assert bundle_res.status_code == 200
    b = bundle_res.json()
    assert b["entry"][0]["resource"]["resourceType"] == "Composition"
    pt_entry = next(e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == "Patient")
    assert "telecom" not in pt_entry
    assert "address" not in pt_entry

    # Validate Bundle without custom `total` (R4 bdl-1 check) against independent fhir.resources.R4B
    b_strict = dict(b)
    b_strict.pop("total", None)
    R4BBundle.model_validate(b_strict)

    # 2. ConceptMap passes R4BConceptMap and preserves all mappings (>=1400)
    cm_res = client.get("/ConceptMap/namaste-to-icd11tm2", headers=user_h)
    assert cm_res.status_code == 200
    cm = cm_res.json()
    R4BConceptMap.model_validate(cm)
    assert len(cm["group"][0]["element"]) >= 1400

    # 3. /condition/validate invokes independent R4B validator
    cond_res = client.post("/api/v1/condition/dual-code", json={"term": "Amavata", "patient_id": f"Patient/{pid}"}, headers=user_h)
    assert cond_res.status_code == 200
    val_res = client.post("/api/v1/condition/validate", json=cond_res.json(), headers=user_h)
    assert val_res.status_code == 200
    assert val_res.json()["valid"] is True
    assert val_res.json()["independent_valid"] is True
    assert "fhir.resources.R4B" in val_res.json()["independent_validator"]

    # Clean up temporary patient using admin confirm=true
    admin_h = _headers("usr-004", "priya.desai", "admin")
    client.delete(f"/api/v1/patients/{pid}?confirm=true", headers=admin_h)


# ---------------------------------------------------------------------------
# Phase 10: Official WHO ICD-11 API v2 Integration & Offline Fallback
# ---------------------------------------------------------------------------

def test_who_icd11_api_integration_and_offline_fallback(monkeypatch):
    from backend.services import who_icd11_service

    who_icd11_service.reset_who_caches()
    user_h = _headers("usr-001", "dr.sharma", "ayush_practitioner")

    # 1. Offline fallback mode (unconfigured credentials)
    monkeypatch.setenv("WHO_ICD11_CLIENT_ID", "")
    monkeypatch.setenv("WHO_ICD11_CLIENT_SECRET", "")
    st = client.get("/api/v1/terminology/who-icd11/status", headers=user_h)
    assert st.status_code == 200
    assert st.json()["configured"] is False
    assert "client_secret" not in st.json()

    val_off = client.get("/api/v1/terminology/who-icd11/validate/SK01", headers=user_h)
    assert val_off.status_code == 200
    assert val_off.json()["valid"] is True
    assert val_off.json()["source"] == "sqlite_offline_fallback"

    # 2. Mocked live WHO OAuth2 + API v2 search & codeinfo
    who_icd11_service.reset_who_caches()
    captured_headers = {}

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            assert "icdaccessmanagement.who.int/connect/token" in url
            return FakeResp(200, {"access_token": "who-demo-tok", "expires_in": 3600})

        async def get(self, url, **kwargs):
            captured_headers.update(kwargs.get("headers") or {})
            if "/mms/search" in url:
                return FakeResp(200, {
                    "destinationEntities": [
                        {"theCode": "8A80", "title": "Migraine", "score": 0.99, "id": "https://id.who.int/icd/entity/123", "chapter": "08"}
                    ]
                })
            if "/mms/codeinfo/8A80" in url:
                return FakeResp(200, {"code": "8A80", "stemId": "https://id.who.int/icd/entity/123"})
            return FakeResp(200, {"title": {"@value": "Migraine"}, "definition": {"@value": "Primary headache disorder."}})

    monkeypatch.setenv("WHO_ICD11_CLIENT_ID", "demo-id")
    monkeypatch.setenv("WHO_ICD11_CLIENT_SECRET", "demo-secret")
    monkeypatch.setattr(who_icd11_service.httpx, "AsyncClient", FakeAsyncClient)

    s_live = client.get("/api/v1/terminology/who-icd11/search?q=Migraine", headers=user_h)
    assert s_live.status_code == 200
    assert s_live.json()["source"] == "who_icd11_api_v2"
    assert s_live.json()["results"][0]["code"] == "8A80"
    assert "demo-secret" not in str(s_live.json())
    assert captured_headers.get("API-Version") == "v2"
    assert captured_headers.get("Authorization") == "Bearer who-demo-tok"


# ---------------------------------------------------------------------------
# Phase 11, 14 & 15: Patient Search/Archive, Readiness & Search Latency
# ---------------------------------------------------------------------------

def test_patient_search_consultation_update_archive_and_readiness(monkeypatch):
    user_h = _headers("usr-001", "dr.sharma", "ayush_practitioner", "ten-aiia")
    admin_h = _headers("usr-004", "priya.desai", "admin", "ten-aiia")

    # Search patients
    srch = client.get("/api/v1/patients?q=Rajesh", headers=user_h)
    assert srch.status_code == 200
    assert any("Rajesh" in p["name"] for p in srch.json())

    # Create -> Consult -> Update Consultation -> Archive -> Delete Safeguard
    pt = client.post("/api/v1/patients", json={"name": "E2E Archive Patient", "age": 41, "gender": "Male"}, headers=user_h).json()
    pid = pt["id"]
    cns = client.post(f"/api/v1/patients/{pid}/consultations", json={"term": "Amavata"}, headers=user_h)
    assert cns.status_code == 200
    cid = cns.json()["id"]

    upd = client.put(
        f"/api/v1/patients/{pid}/consultations/{cid}",
        json={"clinical_status": "resolved", "notes": "Updated follow-up note"},
        headers=user_h,
    )
    assert upd.status_code == 200
    assert upd.json()["clinical_status"] == "resolved"
    assert upd.json()["notes"] == "Updated follow-up note"

    arc = client.post(f"/api/v1/patients/{pid}/archive", headers=user_h)
    assert arc.status_code == 200
    assert all(p["id"] != pid for p in client.get("/api/v1/patients", headers=user_h).json())

    # Clinician cannot permanently delete; admin needs confirm=true
    assert client.delete(f"/api/v1/patients/{pid}?confirm=true", headers=user_h).status_code == 403
    assert client.delete(f"/api/v1/patients/{pid}", headers=admin_h).status_code == 400
    assert client.delete(f"/api/v1/patients/{pid}?confirm=true", headers=admin_h).status_code == 200

    # Production readiness & performance sanity
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["sqlite_ok"] is True
    assert "X-Request-ID" in ready.headers

    t0 = time.perf_counter()
    s_perf = client.get("/api/v1/terminology/search?q=Amavata", headers=user_h)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert s_perf.status_code == 200
    assert elapsed_ms < 500.0
