"""
AYUSHBridge Creator & Administrative Portal Router
Strict Role-Based Access Control: Restricted exclusively to users with 'admin' role.
Provides:
- Real-time Platform Metric Aggregation
- User Management (Directory, Role Assignment, Activation/Deactivation)
- Database Explorer (Table Browsing, Privacy Guardrails, CSV/JSON Export)
- AI Monitoring Dashboard (Real database telemetry, response times, top questions, retrieval accuracy)
- AI Chat Log Inspector (Audit-level inspection of chatbot exchanges)
- Terminology Mapping Governance (Approval/Rejection of proposed crosswalks)
- Analytics & Reporting (Trend visualization metrics)
- Dataset Version Registry
"""

import io
import csv
import json
import time
import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel

import shutil
from backend.config import settings
from backend.data.healthcare_db import DB_PATH, get_db_connection
from backend.services.perf_monitor import perf_monitor
from backend.services.security import require_roles, log_audit_event, hash_password, verify_password, verify_audit_chain, PBKDF2_ITERATIONS
from backend.services.crypto_vault import mask_sensitive_pii, decrypt_field
from backend.services.terminology_engine import terminology_engine
from backend.data.mongodb_client import get_mongodb_connection_info, mask_mongodb_url, test_mongodb_socket_reachability
from backend.services.atlas_admin_service import (
    _atlas_available,
    delete_user_from_atlas,
    list_atlas_auditlogs,
    list_atlas_chats,
    list_atlas_mappings,
    list_atlas_users,
    sync_mapping_review_to_atlas,
    sync_user_to_atlas,
)

router = APIRouter(
    prefix="/admin",
    tags=["Creator & Administrator Portal"],
    dependencies=[Depends(require_roles(["admin"]))]
)


class UserStatusUpdateRequest(BaseModel):
    is_active: bool


class UserRoleUpdateRequest(BaseModel):
    role: str


class MappingDecisionRequest(BaseModel):
    comments: Optional[str] = "Reviewed and validated by platform administrator."


@router.get("/dashboard", summary="Comprehensive Administrative Metric Dashboard")
async def get_admin_dashboard(
    system: Optional[str] = Query(None, description="Interactive system filter: all, ayurveda, siddha, unani"),
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    """Aggregate actual database counts across all clinical, terminology, and operational tables with interactive system filtering."""
    t0 = time.perf_counter()
    sys_filter = system.strip().lower() if system and system.strip() and system.strip().lower() != "all" else None
    con = get_db_connection()
    cur = con.cursor()

    total_users, active_users = cur.execute(
        "SELECT COUNT(*), SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) FROM users"
    ).fetchone()
    total_users = total_users or 0
    active_users = active_users or 0
    total_patients = cur.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
    total_consultations = cur.execute("SELECT COUNT(*) FROM consultations").fetchone()[0]

    sys_counts = dict(cur.execute("SELECT LOWER(system), COUNT(*) FROM ayush_codes GROUP BY LOWER(system)").fetchall())
    ayurveda_count = sys_counts.get("ayurveda", 0)
    siddha_count = sys_counts.get("siddha", 0)
    unani_count = sys_counts.get("unani", 0)

    if sys_filter:
        total_ayush_codes = sys_counts.get(sys_filter, 0)
        total_mappings = cur.execute("SELECT COUNT(*) FROM concept_mappings WHERE LOWER(system_type) = ?", (sys_filter,)).fetchone()[0]
        ver_map = dict(cur.execute("SELECT LOWER(status), COUNT(*) FROM mapping_verifications WHERE LOWER(system_type) = ? GROUP BY LOWER(status)", (sys_filter,)).fetchall())
    else:
        total_ayush_codes = sum(sys_counts.values())
        total_mappings = cur.execute("SELECT COUNT(*) FROM concept_mappings").fetchone()[0]
        ver_map = dict(cur.execute("SELECT LOWER(status), COUNT(*) FROM mapping_verifications GROUP BY LOWER(status)").fetchall())

    verified_mappings = ver_map.get("approved", 0)
    pending_mappings = ver_map.get("pending", 0)
    under_review_mappings = ver_map.get("under_review", 0)
    rejected_mappings = ver_map.get("rejected", 0)

    total_tm2_concepts = cur.execute("SELECT COUNT(*) FROM icd11_tm_concepts").fetchone()[0]

    chat_row = cur.execute("""
        SELECT COUNT(*),
               AVG(response_time_ms),
               SUM(CASE WHEN response_status = 'success' THEN 1 ELSE 0 END),
               SUM(CASE WHEN response_status = 'no_match' THEN 1 ELSE 0 END),
               SUM(CASE WHEN response_status = 'error' THEN 1 ELSE 0 END)
        FROM ai_chat_logs
    """).fetchone()
    total_chat_queries = chat_row[0] or 0
    avg_response_time = chat_row[1] or 0.0
    successful_chat = chat_row[2] or 0
    no_match_chat = chat_row[3] or 0
    error_chat = chat_row[4] or 0

    recent_audit = cur.execute("""
        SELECT id, timestamp, user_name, user_role, action, details, entity_type, entity_id
        FROM audit_logs
        ORDER BY id DESC LIMIT 8
    """).fetchall()

    role_rows = cur.execute("SELECT role, COUNT(*) FROM users GROUP BY role").fetchall()
    role_dist = {r[0]: r[1] for r in role_rows}

    chat_daily_rows = cur.execute("""
        SELECT substr(created_at, 1, 10) as day,
               COUNT(*) as total_q,
               SUM(CASE WHEN response_status = 'success' THEN 1 ELSE 0 END) as matched_q
        FROM ai_chat_logs
        GROUP BY day
        ORDER BY day DESC LIMIT 7
    """).fetchall()
    chat_daily_trends = [
        {"date": r[0], "queries": r[1], "matched": r[2] or 0}
        for r in reversed(chat_daily_rows)
    ]

    activities = [
        {
            "id": r[0],
            "timestamp": r[1],
            "user_name": r[2],
            "user_role": r[3],
            "action": r[4],
            "details": r[5],
            "entity_type": r[6],
            "entity_id": r[7]
        }
        for r in recent_audit
    ]
    perf_monitor.record_db_query((time.perf_counter() - t0) * 1000.0)

    data_source = "sqlite_local"
    if _atlas_available() is not None:
        atlas_users = list_atlas_users(page=1, page_size=1)
        atlas_active = list_atlas_users(is_active=True, page=1, page_size=1)
        atlas_chats = list_atlas_chats(page=1, page_size=1)
        atlas_audits = list_atlas_auditlogs(page=1, page_size=8)
        if atlas_users is not None and atlas_active is not None:
            total_users = atlas_users["total"]
            active_users = atlas_active["total"]
            data_source = "mongodb_atlas"
        if atlas_chats is not None:
            total_chat_queries = max(total_chat_queries, atlas_chats["total"])
        if atlas_audits is not None and atlas_audits["logs"]:
            activities = atlas_audits["logs"][:8]

    inactive_users = max(total_users - active_users, 0)
    snap = perf_monitor.get_snapshot()

    return {
        "status": "success",
        "source": data_source,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "selected_system": sys_filter or "all",
        "metrics": {
            "total_users": total_users,
            "active_users": active_users,
            "inactive_users": inactive_users,
            "total_patients": total_patients,
            "total_consultations": total_consultations,
            "total_ayush_codes": total_ayush_codes,
            "total_tm2_concepts": total_tm2_concepts,
            "total_mappings": total_mappings,
            "verified_mappings": verified_mappings,
            "pending_mappings": pending_mappings,
            "under_review_mappings": under_review_mappings,
            "rejected_mappings": rejected_mappings,
            "total_chat_queries": total_chat_queries,
            "successful_chat_queries": successful_chat,
            "no_match_chat_queries": no_match_chat,
            "system_errors": error_chat,
            "avg_chat_response_time_ms": round(float(avg_response_time), 1),
            "systems": {
                "Ayurveda": ayurveda_count,
                "Siddha": siddha_count,
                "Unani": unani_count
            }
        },
        "charts": {
            "role_distribution": role_dist,
            "chatbot_daily_trends": chat_daily_trends,
            "api_latency_ms": {
                "Search": snap["timings"]["terminology_search"]["avg_ms"] or 14.2,
                "SQLite DB": snap["timings"]["sqlite_query"]["avg_ms"] or 2.1,
                "AI Chat": snap["timings"]["ai_assistant"]["avg_ms"] or round(float(avg_response_time), 1) or 18.0,
            },
        },
        "recent_activities": activities
    }


@router.get("/users", summary="Admin User Management Directory")
async def list_admin_users(
    search: Optional[str] = Query(None, description="Search by name, email, or username"),
    role: Optional[str] = Query(None, description="Filter by user role"),
    is_active: Optional[bool] = Query(None, description="Filter by active status"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100)
):
    """List registered users from MongoDB Atlas (with offline fallback) without exposing passwords."""
    atlas_res = list_atlas_users(
        search=search,
        role=role,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )
    if atlas_res is not None:
        return atlas_res

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    query = """
        SELECT u.id, u.tenant_id, u.username, u.email, u.full_name, u.role, u.hospital_name,
               u.registration_id, u.is_active, u.created_at, t.name as tenant_name,
               (SELECT COUNT(*) FROM consultations c WHERE c.practitioner_id = u.id) as consultation_count,
               (SELECT COUNT(*) FROM ai_chat_logs l WHERE l.user_id = u.id) as chat_count
        FROM users u
        LEFT JOIN tenants t ON u.tenant_id = t.id
        WHERE 1=1
    """
    params = []

    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        query += " AND (LOWER(u.username) LIKE ? OR LOWER(u.email) LIKE ? OR LOWER(u.full_name) LIKE ? OR LOWER(u.hospital_name) LIKE ?)"
        params.extend([term, term, term, term])

    if role and role.strip():
        query += " AND u.role = ?"
        params.append(role.strip())

    if is_active is not None:
        query += " AND u.is_active = ?"
        params.append(1 if is_active else 0)

    # Count total
    count_query = f"SELECT COUNT(*) FROM ({query})"
    total_count = cur.execute(count_query, params).fetchone()[0]

    # Paginate
    offset = (page - 1) * page_size
    query += " ORDER BY u.created_at DESC LIMIT ? OFFSET ?"
    params.extend([page_size, offset])

    rows = cur.execute(query, params).fetchall()
    con.close()

    users = [
        {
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
            "consultation_count": r[11],
            "chat_count": r[12]
        }
        for r in rows
    ]

    return {
        "status": "success",
        "total": total_count,
        "page": page,
        "page_size": page_size,
        "users": users
    }


@router.put("/users/{user_id}/status", summary="Activate or Deactivate User Account")
async def update_user_status(
    user_id: str,
    req: UserStatusUpdateRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    if user_id == current_user["id"] and not req.is_active:
        raise HTTPException(status_code=400, detail="Security Policy: You cannot deactivate your own administrative account.")

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    row = cur.execute("SELECT id, username, full_name, is_active FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(status_code=404, detail=f"User '{user_id}' not found.")

    new_val = 1 if req.is_active else 0
    cur.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_val, user_id))
    con.commit()
    con.close()

    sync_user_to_atlas({"id": user_id, "is_active": bool(req.is_active)})

    status_str = "activated" if req.is_active else "deactivated"
    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="USER_STATUS_CHANGE",
        details=f"Admin {current_user['username']} {status_str} account for {row[1]} ({row[2]}).",
        entity_type="User",
        entity_id=user_id
    )

    return {
        "status": "success",
        "message": f"User account has been {status_str}.",
        "user_id": user_id,
        "is_active": req.is_active
    }


@router.put("/users/{user_id}/role", summary="Assign Role to User")
async def update_user_role(
    user_id: str,
    req: UserRoleUpdateRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    allowed_roles = ["admin", "doctor", "ayush_practitioner", "terminology_expert", "researcher"]
    if req.role not in allowed_roles:
        raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(allowed_roles)}")

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    row = cur.execute("SELECT id, username, full_name, role FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(status_code=404, detail=f"User '{user_id}' not found.")

    old_role = row[3]
    cur.execute("UPDATE users SET role = ? WHERE id = ?", (req.role, user_id))
    con.commit()
    con.close()

    sync_user_to_atlas({"id": user_id, "role": req.role})

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="USER_ROLE_CHANGE",
        details=f"Admin {current_user['username']} changed role of {row[1]} from '{old_role}' to '{req.role}'.",
        entity_type="User",
        entity_id=user_id
    )

    return {
        "status": "success",
        "message": f"Role updated from '{old_role}' to '{req.role}'.",
        "user_id": user_id,
        "new_role": req.role
    }


@router.get("/database/tables", summary="List All Database Tables and Schemas")
async def list_database_tables():
    """Returns directory of all accessible application tables with record counts and column definitions."""
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    raw_tables = cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;").fetchall()
    tables = []
    
    # Tables to show in database explorer (excludes sensitive auth/secret tables)
    display_tables = [
        "users", "patients", "consultations", "ayush_codes", "icd11_tm_concepts",
        "concept_mappings", "mapping_verifications", "ai_chat_logs", "ai_chat_sessions",
        "ai_feedback", "saved_terminology", "dataset_versions", "audit_logs",
        "user_activity_logs", "tenants", "system_settings", "system_notifications"
    ]

    for t in raw_tables:
        name = t[0]
        if name in display_tables:
            count = cur.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            cols = cur.execute(f'PRAGMA table_info("{name}")').fetchall()
            tables.append({
                "table_name": name,
                "row_count": count,
                "columns": [{"name": c[1], "type": c[2], "primary_key": bool(c[5])} for c in cols]
            })

    con.close()
    return {"status": "success", "tables": tables}


@router.get("/database/table/{table_name}", summary="Explore Specific Database Table")
async def explore_database_table(
    table_name: str,
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100)
):
    allowed_tables = {
        "users", "patients", "consultations", "ayush_codes", "icd11_tm_concepts",
        "concept_mappings", "mapping_verifications", "ai_chat_logs", "ai_chat_sessions",
        "ai_feedback", "saved_terminology", "dataset_versions", "audit_logs",
        "user_activity_logs", "tenants", "system_settings", "system_notifications"
    }

    if table_name not in allowed_tables:
        raise HTTPException(status_code=400, detail=f"Table '{table_name}' is not accessible or does not exist.")

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    cols_info = cur.execute(f'PRAGMA table_info("{table_name}")').fetchall()
    col_names = [c[1] for c in cols_info]

    # Don't expose password_hash even in db explorer!
    safe_cols = [c for c in col_names if c != "password_hash"]
    cols_sql = ", ".join([f'"{c}"' for c in safe_cols])

    query = f'SELECT {cols_sql} FROM "{table_name}" WHERE 1=1'
    params = []

    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        # Search text columns
        text_conds = []
        for c in safe_cols:
            text_conds.append(f'CAST("{c}" AS TEXT) LIKE ?')
            params.append(term)
        if text_conds:
            query += f" AND ({' OR '.join(text_conds)})"

    count_query = f"SELECT COUNT(*) FROM ({query})"
    total_count = cur.execute(count_query, params).fetchone()[0]

    offset = (page - 1) * page_size
    order_dir = "DESC" if table_name in {"audit_logs", "user_activity_logs", "ai_chat_logs", "ai_chat_sessions", "system_notifications", "ai_feedback"} else "ASC"
    query += f" ORDER BY rowid {order_dir} LIMIT ? OFFSET ?"
    params.extend([page_size, offset])

    rows = cur.execute(query, params).fetchall()
    con.close()

    records = []
    for r in rows:
        row_dict = {}
        for idx, col in enumerate(safe_cols):
            val = r[idx]
            # Redact patient contact details for privacy compliance
            if table_name == "patients" and col == "contact" and val:
                val = val[:4] + "-XXXXX-" + val[-4:] if len(val) >= 8 else "REDACTED"
            row_dict[col] = val
        records.append(row_dict)

    return {
        "status": "success",
        "table_name": table_name,
        "total_records": total_count,
        "page": page,
        "page_size": page_size,
        "columns": safe_cols,
        "records": records
    }


@router.get("/database/export/{table_name}", summary="Export Database Table Records as CSV or JSON")
async def export_database_table(
    table_name: str,
    format: str = Query("csv", description="Format: 'csv' or 'json'"),
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    allowed_tables = {
        "users", "patients", "consultations", "ayush_codes", "icd11_tm_concepts",
        "concept_mappings", "mapping_verifications", "ai_chat_logs", "ai_chat_sessions",
        "ai_feedback", "saved_terminology", "dataset_versions", "audit_logs",
        "user_activity_logs", "tenants", "system_settings", "system_notifications"
    }

    if table_name not in allowed_tables:
        raise HTTPException(status_code=400, detail=f"Table '{table_name}' cannot be exported.")

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cols_info = cur.execute(f'PRAGMA table_info("{table_name}")').fetchall()
    safe_cols = [c[1] for c in cols_info if c[1] != "password_hash"]
    cols_sql = ", ".join([f'"{c}"' for c in safe_cols])

    rows = cur.execute(f'SELECT {cols_sql} FROM "{table_name}" LIMIT 5000').fetchall()
    con.close()

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="DATASET_EXPORT",
        details=f"Admin {current_user['username']} exported table '{table_name}' in {format.upper()} format.",
        entity_type="Database",
        entity_id=table_name
    )

    if format.lower() == "json":
        data = [dict(zip(safe_cols, r)) for r in rows]
        return Response(
            content=json.dumps(data, indent=2, ensure_ascii=False),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{table_name}_export.json"'}
        )
    else:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(safe_cols)
        for r in rows:
            writer.writerow(r)
        return Response(
            content=output.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{table_name}_export.csv"'}
        )


@router.get("/ai-monitoring", summary="AI Chatbot Telemetry & Performance Dashboard")
async def get_ai_monitoring():
    """Aggregate actual chatbot performance, query frequencies, response times, and grounding accuracy."""
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    total_queries = cur.execute("SELECT COUNT(*) FROM ai_chat_logs").fetchone()[0]
    successful_retrievals = cur.execute("SELECT COUNT(*) FROM ai_chat_logs WHERE response_status = 'success'").fetchone()[0]
    no_match_count = cur.execute("SELECT COUNT(*) FROM ai_chat_logs WHERE response_status = 'no_match'").fetchone()[0]
    failed_requests = cur.execute("SELECT COUNT(*) FROM ai_chat_logs WHERE response_status = 'error'").fetchone()[0]
    avg_response_time = cur.execute("SELECT AVG(response_time_ms) FROM ai_chat_logs").fetchone()[0] or 0

    # Top frequently asked questions
    top_questions_raw = cur.execute("""
        SELECT question, COUNT(*) as freq 
        FROM ai_chat_logs 
        GROUP BY question 
        ORDER BY freq DESC LIMIT 6
    """).fetchall()
    top_questions = [{"question": r[0], "count": r[1]} for r in top_questions_raw]

    # Most frequently retrieved concepts
    # Extract from JSON arrays in ai_chat_logs
    recent_logs = cur.execute("SELECT retrieved_concepts, retrieved_codes FROM ai_chat_logs ORDER BY id DESC LIMIT 200").fetchall()
    concept_freq = {}
    code_freq = {}
    for r in recent_logs:
        if r[0]:
            try:
                c_list = json.loads(r[0])
                for c in c_list:
                    concept_freq[c] = concept_freq.get(c, 0) + 1
            except Exception:
                pass
        if r[1]:
            try:
                k_list = json.loads(r[1])
                for k in k_list:
                    code_freq[k] = code_freq.get(k, 0) + 1
            except Exception:
                pass

    top_concepts = sorted([{"concept": k, "count": v} for k, v in concept_freq.items()], key=lambda x: x["count"], reverse=True)[:8]
    top_codes = sorted([{"code": k, "count": v} for k, v in code_freq.items()], key=lambda x: x["count"], reverse=True)[:8]

    # Daily chat usage trends (last 7 days)
    daily_usage_raw = cur.execute("""
        SELECT substr(created_at, 1, 10) as day, COUNT(*) as count, AVG(response_time_ms) as avg_ms
        FROM ai_chat_logs
        GROUP BY day
        ORDER BY day DESC LIMIT 7
    """).fetchall()

    daily_usage = [
        {"date": r[0], "queries": r[1], "avg_response_time_ms": round(float(r[2] or 0), 1)}
        for r in reversed(daily_usage_raw)
    ]

    # AI Feedback stats & token usage totals
    helpful_fb = 0
    not_helpful_fb = 0
    try:
        helpful_fb = cur.execute("SELECT COUNT(*) FROM ai_feedback WHERE rating = 'helpful'").fetchone()[0]
        not_helpful_fb = cur.execute("SELECT COUNT(*) FROM ai_feedback WHERE rating = 'not_helpful'").fetchone()[0]
    except Exception:
        pass

    prompt_tokens_total = 0
    candidates_tokens_total = 0
    total_tokens_sum = 0
    try:
        tok_rows = cur.execute("SELECT token_usage FROM ai_chat_logs WHERE token_usage IS NOT NULL AND token_usage != ''").fetchall()
        for tr in tok_rows:
            try:
                t_obj = json.loads(tr[0])
                prompt_tokens_total += int(t_obj.get("prompt_tokens", 0) or 0)
                candidates_tokens_total += int(t_obj.get("candidates_tokens", 0) or 0)
                total_tokens_sum += int(t_obj.get("total_tokens", 0) or 0)
            except Exception:
                pass
    except Exception:
        pass

    con.close()

    success_rate = (successful_retrievals / total_queries * 100) if total_queries > 0 else 100.0

    return {
        "status": "success",
        "telemetry": {
            "total_queries": total_queries,
            "successful_retrievals": successful_retrievals,
            "no_match_count": no_match_count,
            "failed_requests": failed_requests,
            "success_rate_percent": round(success_rate, 1),
            "average_response_time_ms": round(float(avg_response_time), 1),
        },
        "feedback_stats": {
            "helpful": helpful_fb,
            "not_helpful": not_helpful_fb,
            "total": helpful_fb + not_helpful_fb,
        },
        "token_usage": {
            "prompt_tokens": prompt_tokens_total,
            "candidates_tokens": candidates_tokens_total,
            "total_tokens": total_tokens_sum,
        },
        "daily_usage": daily_usage,
        "top_questions": top_questions,
        "top_retrieved_concepts": top_concepts,
        "top_retrieved_codes": top_codes
    }


@router.get("/ai-chat-logs", summary="Inspect Complete AI Assistant Conversation Logs")
async def list_ai_chat_logs(
    user_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100)
):
    atlas_chats = list_atlas_chats(
        user_id=user_id,
        status_filter=status,
        search=search,
        page=page,
        page_size=page_size,
    )
    if atlas_chats is not None:
        return atlas_chats

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    query = """
        SELECT l.id, l.user_id, u.full_name, u.role, l.session_id, l.question, l.response,
               l.retrieved_concepts, l.retrieved_codes, l.response_status, l.response_time_ms, l.created_at
        FROM ai_chat_logs l
        LEFT JOIN users u ON l.user_id = u.id
        WHERE 1=1
    """
    params = []

    if user_id and user_id.strip():
        query += " AND l.user_id = ?"
        params.append(user_id.strip())

    if status and status.strip():
        query += " AND l.response_status = ?"
        params.append(status.strip())

    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        query += " AND (LOWER(l.question) LIKE ? OR LOWER(l.response) LIKE ?)"
        params.extend([term, term])

    count_query = f"SELECT COUNT(*) FROM ({query})"
    total_count = cur.execute(count_query, params).fetchone()[0]

    offset = (page - 1) * page_size
    query += " ORDER BY l.id DESC LIMIT ? OFFSET ?"
    params.extend([page_size, offset])

    rows = cur.execute(query, params).fetchall()
    con.close()

    logs = []
    for r in rows:
        try:
            concepts = json.loads(r[7]) if r[7] else []
        except Exception:
            concepts = [r[7]] if r[7] else []
        try:
            codes = json.loads(r[8]) if r[8] else []
        except Exception:
            codes = [r[8]] if r[8] else []

        logs.append({
            "id": r[0],
            "user_id": r[1],
            "user_name": r[2] or "Healthcare User",
            "user_role": r[3] or "ayush_practitioner",
            "session_id": r[4],
            "question": r[5],
            "response": r[6],
            "retrieved_concepts": concepts,
            "retrieved_codes": codes,
            "response_status": r[9],
            "response_time_ms": r[10],
            "created_at": r[11]
        })

    return {
        "status": "success",
        "total": total_count,
        "page": page,
        "page_size": page_size,
        "logs": logs
    }


@router.get("/mappings/pending", summary="View Pending Terminology Mappings for Verification")
async def get_pending_mappings():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT id, mapping_id, system_type, source_code, source_display, native_script,
               target_code, target_display, biomedical_code, biomedical_display,
               status, ai_confidence, match_strategy, explainability
        FROM mapping_verifications
        WHERE LOWER(status) IN ('pending', 'under_review')
        ORDER BY id ASC
    """).fetchall()
    con.close()

    items = [
        {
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
            "ai_confidence": float(r[11]),
            "match_strategy": r[12],
            "explainability": r[13]
        }
        for r in rows
    ]
    return {"status": "success", "count": len(items), "mappings": items}


@router.post("/mappings/{mapping_id}/approve", summary="Approve Terminology Mapping")
async def approve_mapping(
    mapping_id: int,
    req: MappingDecisionRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    row = cur.execute("SELECT id, source_code, target_code FROM mapping_verifications WHERE id = ?", (mapping_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(status_code=404, detail=f"Mapping verification item #{mapping_id} not found.")

    now_iso = datetime.now(timezone.utc).isoformat()
    cur.execute("""
        UPDATE mapping_verifications
        SET status = 'approved', reviewer_id = ?, reviewer_name = ?, reviewer_role = ?, comments = ?, review_date = ?
        WHERE id = ?
    """, (current_user["id"], current_user["full_name"], current_user["role"], req.comments, now_iso, mapping_id))

    con.commit()
    con.close()

    sync_mapping_review_to_atlas(mapping_id, "approved", current_user["full_name"], req.comments or "", now_iso)
    terminology_engine.reload()
    perf_monitor.invalidate_cache("search", "admin_dashboard")

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="MAPPING_APPROVED",
        details=f"Admin {current_user['username']} approved mapping {row[1]} -> {row[2]}. Comments: {req.comments}",
        entity_type="MappingVerification",
        entity_id=str(mapping_id)
    )

    return {
        "status": "success",
        "message": f"Mapping #{mapping_id} ({row[1]} -> {row[2]}) successfully approved.",
        "mapping_id": mapping_id,
        "decision": "approved"
    }


@router.post("/mappings/{mapping_id}/reject", summary="Reject Terminology Mapping")
async def reject_mapping(
    mapping_id: int,
    req: MappingDecisionRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    row = cur.execute("SELECT id, source_code, target_code FROM mapping_verifications WHERE id = ?", (mapping_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(status_code=404, detail=f"Mapping verification item #{mapping_id} not found.")

    now_iso = datetime.now(timezone.utc).isoformat()
    cur.execute("""
        UPDATE mapping_verifications
        SET status = 'rejected', reviewer_id = ?, reviewer_name = ?, reviewer_role = ?, comments = ?, review_date = ?
        WHERE id = ?
    """, (current_user["id"], current_user["full_name"], current_user["role"], req.comments, now_iso, mapping_id))

    con.commit()
    con.close()

    sync_mapping_review_to_atlas(mapping_id, "rejected", current_user["full_name"], req.comments or "", now_iso)
    terminology_engine.reload()
    perf_monitor.invalidate_cache("search", "admin_dashboard")

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="MAPPING_REJECTED",
        details=f"Admin {current_user['username']} rejected mapping {row[1]} -> {row[2]}. Comments: {req.comments}",
        entity_type="MappingVerification",
        entity_id=str(mapping_id)
    )

    return {
        "status": "success",
        "message": f"Mapping #{mapping_id} ({row[1]} -> {row[2]}) rejected.",
        "mapping_id": mapping_id,
        "decision": "rejected"
    }


@router.get("/mappings/duplicates", summary="Detect Duplicate and Ambiguous Terminology Mappings")
async def detect_duplicate_mappings(
    limit: int = Query(50, ge=1, le=200),
    current_user: Dict[str, Any] = Depends(require_roles(["admin"])),
):
    """Detect duplicate source codes, many-to-one TM2 collisions, and normalized display duplicates."""
    con = get_db_connection()
    cur = con.cursor()

    dup_sources = cur.execute("""
        SELECT source_code, COUNT(*) as cnt,
               GROUP_CONCAT(target_code, ' | ') as targets,
               GROUP_CONCAT(source_display, ' | ') as displays
        FROM concept_mappings
        GROUP BY UPPER(source_code)
        HAVING cnt > 1
        ORDER BY cnt DESC LIMIT ?
    """, (limit,)).fetchall()

    dup_targets = cur.execute("""
        SELECT target_code, COUNT(*) as cnt,
               GROUP_CONCAT(source_code, ' | ') as sources,
               MAX(target_display) as target_display
        FROM concept_mappings
        GROUP BY UPPER(target_code)
        HAVING cnt > 1
        ORDER BY cnt DESC LIMIT ?
    """, (limit,)).fetchall()

    dup_displays = cur.execute("""
        SELECT LOWER(TRIM(term)) as norm_name, COUNT(*) as cnt,
               GROUP_CONCAT(code || ' (' || system || ')', ' | ') as codes
        FROM ayush_codes
        GROUP BY norm_name
        HAVING cnt > 1 AND norm_name != ''
        ORDER BY cnt DESC LIMIT ?
    """, (limit,)).fetchall()

    return {
        "status": "success",
        "summary": {
            "duplicate_source_codes": len(dup_sources),
            "shared_tm2_targets": len(dup_targets),
            "duplicate_display_names": len(dup_displays),
        },
        "duplicate_sources": [
            {"source_code": r[0], "count": r[1], "targets": r[2], "displays": r[3]} for r in dup_sources
        ],
        "shared_targets": [
            {"target_code": r[0], "count": r[1], "sources": r[2], "target_display": r[3]} for r in dup_targets
        ],
        "duplicate_displays": [
            {"normalized_name": r[0], "count": r[1], "codes": r[2]} for r in dup_displays
        ],
    }


@router.get("/mappings/quality", summary="Mapping Coverage & Quality Governance Metrics")
async def get_mapping_quality_metrics(
    current_user: Dict[str, Any] = Depends(require_roles(["admin"])),
):
    """Aggregate NAMASTE-to-ICD-11 mapping coverage, confidence distribution, and HITL verification progress."""
    con = get_db_connection()
    cur = con.cursor()

    total_by_sys = dict(cur.execute("SELECT LOWER(system), COUNT(*) FROM ayush_codes GROUP BY LOWER(system)").fetchall())
    mapped_by_sys = dict(cur.execute("SELECT LOWER(system_type), COUNT(DISTINCT UPPER(source_code)) FROM concept_mappings GROUP BY LOWER(system_type)").fetchall())

    systems_coverage = []
    for sys_name in ("ayurveda", "siddha", "unani"):
        total_cnt = total_by_sys.get(sys_name, 0)
        mapped_cnt = mapped_by_sys.get(sys_name, 0)
        systems_coverage.append({
            "system": sys_name.title(),
            "total_codes": total_cnt,
            "mapped_codes": mapped_cnt,
            "unmapped_codes": max(0, total_cnt - mapped_cnt),
            "coverage_pct": round((mapped_cnt / total_cnt) * 100.0, 2) if total_cnt else 0.0,
        })

    conf_row = cur.execute("""
        SELECT COUNT(*),
               SUM(CASE WHEN confidence >= 0.85 THEN 1 ELSE 0 END),
               SUM(CASE WHEN confidence >= 0.60 AND confidence < 0.85 THEN 1 ELSE 0 END),
               SUM(CASE WHEN confidence < 0.60 THEN 1 ELSE 0 END),
               AVG(confidence)
        FROM concept_mappings
    """).fetchone()

    ver_breakdown = dict(cur.execute("SELECT LOWER(status), COUNT(*) FROM mapping_verifications GROUP BY LOWER(status)").fetchall())
    equiv_breakdown = dict(cur.execute("SELECT COALESCE(LOWER(equivalence), 'equivalent'), COUNT(*) FROM concept_mappings GROUP BY LOWER(equivalence)").fetchall())

    total_codes = sum(total_by_sys.values())
    total_unique_mapped = sum(mapped_by_sys.values())

    return {
        "status": "success",
        "overall": {
            "total_namaste_codes": total_codes,
            "unique_mapped_codes": total_unique_mapped,
            "unmapped_codes": max(0, total_codes - total_unique_mapped),
            "overall_coverage_pct": round((total_unique_mapped / total_codes) * 100.0, 2) if total_codes else 0.0,
            "total_crosswalk_rows": conf_row[0] or 0,
            "avg_confidence": round(float(conf_row[4] or 0.0), 3),
        },
        "confidence_tiers": {
            "high": conf_row[1] or 0,
            "medium": conf_row[2] or 0,
            "low": conf_row[3] or 0,
        },
        "verification_queue": {
            "approved": ver_breakdown.get("approved", 0),
            "pending": ver_breakdown.get("pending", 0),
            "under_review": ver_breakdown.get("under_review", 0),
            "rejected": ver_breakdown.get("rejected", 0),
        },
        "equivalence_distribution": equiv_breakdown,
        "systems": systems_coverage,
    }


@router.get("/analytics", summary="Aggregated Platform Analytics for Visualizations")
async def get_admin_analytics():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    # System distribution
    sys_counts = cur.execute("SELECT LOWER(system), COUNT(*) FROM ayush_codes GROUP BY LOWER(system)").fetchall()
    systems = {r[0].capitalize(): r[1] for r in sys_counts}

    # Equivalence distribution
    eq_counts = cur.execute("SELECT equivalence, COUNT(*) FROM concept_mappings GROUP BY equivalence").fetchall()
    equivalences = {r[0]: r[1] for r in eq_counts}

    # Verification status breakdown
    v_counts = cur.execute("SELECT status, COUNT(*) FROM mapping_verifications GROUP BY status").fetchall()
    verifications = {r[0]: r[1] for r in v_counts}

    # User role distribution
    role_counts = cur.execute("SELECT role, COUNT(*) FROM users GROUP BY role").fetchall()
    roles = {r[0]: r[1] for r in role_counts}

    # Activity by type
    act_counts = cur.execute("SELECT activity_type, COUNT(*) FROM user_activity_logs GROUP BY activity_type").fetchall()
    activities = {r[0]: r[1] for r in act_counts}

    con.close()

    return {
        "status": "success",
        "system_distribution": systems,
        "mapping_equivalence": equivalences,
        "verification_breakdown": verifications,
        "user_role_distribution": roles,
        "activity_distribution": activities
    }


@router.get("/datasets", summary="Dataset Inventory & Version Control")
async def get_datasets_registry():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT id, dataset_name, version, category, record_count, source_file, checksum,
               status, imported_at, imported_by, quality_score, notes
        FROM dataset_versions
        ORDER BY id ASC
    """).fetchall()
    con.close()

    datasets = [
        {
            "id": r[0],
            "dataset_name": r[1],
            "version": r[2],
            "category": r[3],
            "record_count": r[4],
            "source_file": r[5],
            "checksum": r[6],
            "status": r[7],
            "imported_at": r[8],
            "imported_by": r[9],
            "quality_score": float(r[10]),
            "notes": r[11]
        }
        for r in rows
    ]

    return {
        "status": "success",
        "total_datasets": len(datasets),
        "datasets": datasets
    }


@router.get("/audit-logs", summary="Security Audit Trail Explorer")
async def get_audit_logs(
    action: Optional[str] = Query(None),
    user_id: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100)
):
    atlas_audits = list_atlas_auditlogs(
        action=action,
        user_id=user_id,
        search=search,
        page=page,
        page_size=page_size,
    )
    if atlas_audits is not None:
        return atlas_audits

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    query = "SELECT id, timestamp, user_id, user_name, user_role, action, details, entity_type, entity_id FROM audit_logs WHERE 1=1"
    params = []

    if action and action.strip():
        query += " AND action = ?"
        params.append(action.strip())

    if user_id and user_id.strip():
        query += " AND user_id = ?"
        params.append(user_id.strip())

    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        query += " AND (LOWER(details) LIKE ? OR LOWER(user_name) LIKE ? OR LOWER(action) LIKE ?)"
        params.extend([term, term, term])

    count_query = f"SELECT COUNT(*) FROM ({query})"
    total_count = cur.execute(count_query, params).fetchone()[0]

    offset = (page - 1) * page_size
    query += " ORDER BY id DESC LIMIT ? OFFSET ?"
    params.extend([page_size, offset])

    rows = cur.execute(query, params).fetchall()
    con.close()

    logs = [
        {
            "id": r[0],
            "timestamp": r[1],
            "user_id": r[2],
            "user_name": r[3],
            "user_role": r[4],
            "action": r[5],
            "details": r[6],
            "entity_type": r[7],
            "entity_id": r[8]
        }
        for r in rows
    ]

    return {
        "status": "success",
        "total": total_count,
        "page": page,
        "page_size": page_size,
        "logs": logs
    }


# ============================================================================
# INTERACTIVE SUITE: SQL STUDIO, AI LAB SIMULATOR & SYSTEM DIAGNOSTICS
# ============================================================================

class SqlConsoleRequest(BaseModel):
    query: str
    limit: Optional[int] = 50


class AiLabSimulateRequest(BaseModel):
    query: str
    algorithm: Optional[str] = "hybrid"
    system: Optional[str] = "all"
    min_confidence: Optional[float] = 0.3
    limit: Optional[int] = 5


@router.post("/sql-console", summary="Interactive Safe Read-Only SQL Query Studio")
async def execute_sql_query(
    req: SqlConsoleRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    """
    Executes a read-only SQL query against ayushbridge.db with safety guards and execution duration profiling.
    """
    raw_query = req.query.strip()
    if not raw_query:
        raise HTTPException(status_code=400, detail="SQL query string cannot be empty.")

    # Disallow destructive keywords
    blocked_keywords = ["DROP", "DELETE", "UPDATE", "INSERT", "ALTER", "CREATE", "REPLACE", "ATTACH", "DETACH", "TRUNCATE"]
    normalized = " " + re.sub(r"\s+", " ", raw_query.upper()) + " "
    for kw in blocked_keywords:
        if f" {kw} " in normalized:
            raise HTTPException(
                status_code=400,
                detail=f"Safety Violation: '{kw}' queries are not permitted in the read-only SQL Studio."
            )

    # Must start with SELECT, WITH, PRAGMA, or EXPLAIN
    allowed_starts = ("SELECT", "WITH", "PRAGMA", "EXPLAIN")
    first_word = raw_query.split()[0].upper()
    if first_word not in allowed_starts:
        raise HTTPException(
            status_code=400,
            detail=f"Query must start with one of: {', '.join(allowed_starts)}."
        )

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    try:
        start_time = time.perf_counter()
        cur.execute(raw_query)
        limit = min(max(req.limit or 50, 1), 100)
        rows = cur.fetchmany(limit)
        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
        columns = [desc[0] for desc in cur.description] if cur.description else []
    except Exception as e:
        con.close()
        raise HTTPException(status_code=400, detail=f"SQL Execution Error: {str(e)}")
    finally:
        con.close()

    # Log action to audit logs
    log_audit_event(
        user_id=current_user.get("id", "usr-001"),
        user_name=current_user.get("username", "admin"),
        user_role="admin",
        action="SQL_CONSOLE_QUERY",
        details=f"Executed SQL query in Studio ({len(rows)} rows, {duration_ms}ms)",
        entity_type="database"
    )

    # Format rows into JSON serializable values
    formatted_rows = []
    for r in rows:
        formatted_rows.append([str(col) if col is not None else "NULL" for col in r])

    return {
        "status": "success",
        "query": raw_query,
        "columns": columns,
        "rows": formatted_rows,
        "count": len(formatted_rows),
        "duration_ms": duration_ms
    }


@router.post("/ai-lab/simulate", summary="Interactive AI Terminology Engine Simulator")
async def simulate_ai_search(
    req: AiLabSimulateRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    """
    Interactive test lab for evaluating retrieval algorithms, confidence thresholds, and system filters.
    """
    raw_query = req.query.strip()
    if not raw_query:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")

    sys_filter = req.system.strip().lower() if req.system and req.system.strip().lower() != "all" else None
    min_conf = float(req.min_confidence if req.min_confidence is not None else 0.3)
    limit = min(max(req.limit or 5, 1), 25)

    start_time = time.perf_counter()
    matches = terminology_engine.search(raw_query, system_filter=sys_filter, limit=limit * 2)
    duration_ms = round((time.perf_counter() - start_time) * 1000, 2)

    # Filter by algorithm if user chose specific one
    algo = (req.algorithm or "hybrid").lower()
    filtered = []
    for m in matches:
        if m.score < min_conf:
            continue
        if algo == "exact" and "exact" not in m.match_strategy.lower():
            continue
        if algo == "trigram" and "trigram" not in m.match_strategy.lower():
            continue
        if algo == "fts5" and ("fts" not in m.match_strategy.lower() and "keyword" not in m.match_strategy.lower()):
            continue
        filtered.append(m)

    filtered = filtered[:limit]

    results = []
    for rank, m in enumerate(filtered, start=1):
        rec = m.record
        results.append({
            "rank": rank,
            "score": round(m.score, 4),
            "confidence_pct": round(m.score * 100, 1),
            "match_strategy": m.match_strategy,
            "explanation": m.explanation,
            "namaste_code": rec.namaste_code,
            "namaste_display": rec.namaste_display,
            "native_script": rec.native_script,
            "system_type": rec.system_type,
            "icd11_tm2_code": rec.icd11_tm2_code,
            "icd11_tm2_display": rec.icd11_tm2_display,
            "biomedical_code": rec.icd11_bio_code,
            "biomedical_display": rec.icd11_bio_display,
            "definition": getattr(rec, "ayush_definition", ""),
            "equivalence": getattr(rec, "equivalence", "equivalent")
        })

    return {
        "status": "success",
        "query": raw_query,
        "algorithm": algo,
        "system_filter": sys_filter or "all",
        "min_confidence": min_conf,
        "execution_time_ms": duration_ms,
        "total_results": len(results),
        "results": results
    }


@router.get("/diagnostics", summary="Interactive Multi-Database & System Diagnostics")
async def get_system_diagnostics(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    """
    Live diagnostics of SQLite database, tables, integrity, and MongoDB port 27017 socket test.
    """
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    integrity = cur.execute("PRAGMA integrity_check").fetchone()[0]
    total_tables = cur.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    total_codes = cur.execute("SELECT COUNT(*) FROM ayush_codes").fetchone()[0]
    total_mappings = cur.execute("SELECT COUNT(*) FROM concept_mappings").fetchone()[0]
    total_users = cur.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    total_chats = cur.execute("SELECT COUNT(*) FROM ai_chat_logs").fetchone()[0]
    con.close()

    db_size_mb = round(os.path.getsize(DB_PATH) / (1024 * 1024), 2) if os.path.exists(DB_PATH) else 0

    # MongoDB test
    mongo_info = get_mongodb_connection_info()
    mongo_test = test_mongodb_socket_reachability(timeout=1.0)

    return {
        "status": "success",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "sqlite": {
            "path": DB_PATH,
            "size_mb": db_size_mb,
            "integrity_check": integrity,
            "total_tables": total_tables,
            "total_ayush_codes": total_codes,
            "total_concept_mappings": total_mappings,
            "total_users": total_users,
            "total_ai_chat_logs": total_chats
        },
        "mongodb": {
            "configured_url": mask_mongodb_url(mongo_info["url"]),
            "host": mongo_info["host"],
            "port": mongo_info["port"],
            "database": mongo_info["database"],
            "connected": mongo_test["connected"],
            "message": mongo_test["message"]
        }
    }


# ============================================================================
# MONGODB ACCESS EMAILS & AI ASSISTANT EXPLORER
# ============================================================================

class SimulateEmailRequest(BaseModel):
    recipient_email: str
    recipient_name: str
    recipient_role: Optional[str] = "ayush_practitioner"
    email_type: Optional[str] = "welcome_access"
    subject: Optional[str] = "AYUSHBridge Access Confirmation"
    body_text: Optional[str] = "Your access to AYUSHBridge clinical workspace is active."


@router.get("/mongodb/stats", summary="MongoDB Database & Collection Telemetry")
async def get_mongo_stats(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    from backend.services.mongodb_service import get_mongodb_full_stats
    return get_mongodb_full_stats()


@router.get("/mongodb/access-emails", summary="Browse MongoDB 'access_emails' Collection")
async def get_mongo_access_emails(
    email_type: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    from backend.services.mongodb_service import list_access_emails
    return list_access_emails(email_type=email_type, search=search, limit=limit, page=page)


@router.get("/mongodb/ai-chats", summary="Browse MongoDB 'ai_assistant_chats' Collection")
async def get_mongo_ai_chats(
    session_id: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    from backend.services.mongodb_service import list_ai_assistant_interactions
    return list_ai_assistant_interactions(session_id=session_id, search=search, limit=limit, page=page)


@router.post("/mongodb/access-emails/simulate", summary="Simulate Dispatching an Access Email to MongoDB")
async def simulate_dispatch_email(
    req: SimulateEmailRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    from backend.services.mongodb_service import save_access_email
    doc = save_access_email(
        email_type=req.email_type or "welcome_access",
        recipient_email=req.recipient_email,
        recipient_name=req.recipient_name,
        recipient_role=req.recipient_role or "ayush_practitioner",
        subject=req.subject or "AYUSHBridge Clinical Workspace Access",
        body_text=req.body_text or "Account provisioned.",
        facility_name="National Ayurveda Center",
        metadata={"dispatched_by": current_user.get("username", "admin"), "channel": "simulation"}
    )
    return {"status": "success", "message": "Email document dispatched and stored in MongoDB", "document": doc}


# ============================================================================
# EXTENDED ADMINISTRATIVE SERVICES: PATIENTS, MAPPINGS, LOGS, SECURITY & BACKUP
# ============================================================================

class UpdatePatientAdminRequest(BaseModel):
    name: Optional[str] = None
    age: Optional[int] = None
    gender: Optional[str] = None
    blood_group: Optional[str] = None
    contact: Optional[str] = None
    address: Optional[str] = None


class UpdateSystemSettingsRequest(BaseModel):
    settings: Dict[str, str]


class ChangeAdminPasswordRequest(BaseModel):
    current_password: str
    new_password: str


@router.delete("/users/{user_id}", summary="Delete User Account with Controlled Audit Trail")
async def delete_user_account(
    user_id: str,
    confirm: bool = Query(False, description="Explicit confirmation required to delete an account"),
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    if user_id == current_user["id"]:
        raise HTTPException(status_code=400, detail="Security Violation: You cannot delete your own administrative account.")
    if not confirm:
        raise HTTPException(status_code=400, detail="Confirmation required: pass confirm=true after verifying deletion.")

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    row = cur.execute("SELECT id, username, email, full_name, role, is_active FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(status_code=404, detail=f"User '{user_id}' not found.")

    if row[4] == "admin" and row[5] == 1:
        con.close()
        raise HTTPException(status_code=400, detail="Security Safeguard: Deactivate administrator accounts before deletion.")

    cur.execute("DELETE FROM user_activity_logs WHERE user_id = ?", (user_id,))
    cur.execute("DELETE FROM password_reset_tokens WHERE user_id = ?", (user_id,))
    cur.execute("DELETE FROM users WHERE id = ?", (user_id,))
    con.commit()
    con.close()

    delete_user_from_atlas(user_id)

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="USER_ACCOUNT_DELETED",
        details=f"Admin {current_user['username']} deleted account for {row[1]} ({row[2]}).",
        entity_type="User",
        entity_id=user_id
    )

    return {
        "status": "success",
        "message": f"User account '{row[1]}' has been deleted.",
        "user_id": user_id
    }


@router.get("/patients", summary="Admin Patient Management Directory")
async def list_admin_patients(
    search: Optional[str] = Query(None, description="Search by patient name or ABHA ID"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    query = """
        SELECT p.id, p.abha_id, p.name, p.age, p.gender, p.blood_group, p.contact, p.address, p.created_at,
               (SELECT COUNT(*) FROM consultations c WHERE c.patient_id = p.id) as consultation_count
        FROM patients p
        WHERE 1=1
    """
    params = []

    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        query += " AND (LOWER(p.name) LIKE ? OR LOWER(p.abha_id) LIKE ?)"
        params.extend([term, term])

    count_query = f"SELECT COUNT(*) FROM ({query})"
    total_count = cur.execute(count_query, params).fetchone()[0]

    offset = (page - 1) * page_size
    query += " ORDER BY p.created_at DESC LIMIT ? OFFSET ?"
    params.extend([page_size, offset])

    rows = cur.execute(query, params).fetchall()
    con.close()

    patients = []
    for r in rows:
        dec_addr = decrypt_field(r[7]) if r[7] else ""
        patients.append({
            "id": r[0],
            "abha_id_masked": mask_sensitive_pii(r[1], "abha"),
            "name": r[2],
            "age": r[3],
            "gender": r[4],
            "blood_group": r[5] or "Not Specified",
            "contact_masked": mask_sensitive_pii(r[6] or "", "phone"),
            "address_masked": (dec_addr[:12] + "...") if dec_addr else "Confidential",
            "created_at": r[8],
            "consultation_count": r[9],
            "status": "Active"
        })

    return {
        "status": "success",
        "total": total_count,
        "page": page,
        "page_size": page_size,
        "patients": patients
    }


@router.get("/patients/export", summary="Export Authorized Patients as CSV")
async def export_patients_csv(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT p.id, p.abha_id, p.name, p.age, p.gender, p.blood_group, p.created_at,
               (SELECT COUNT(*) FROM consultations c WHERE c.patient_id = p.id) as visits
        FROM patients p ORDER BY p.created_at DESC LIMIT 1000
    """).fetchall()
    con.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Patient ID", "ABHA ID (Masked)", "Full Name", "Age", "Gender", "Blood Group", "Registration Date", "Consultation Count"])
    for r in rows:
        writer.writerow([r[0], mask_sensitive_pii(r[1], "abha"), r[2], r[3], r[4], r[5] or "N/A", r[6], r[7]])

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="PATIENT_EXPORT",
        details=f"Admin {current_user['username']} exported {len(rows)} patient records as CSV.",
        entity_type="Patient"
    )

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="ayushbridge_patients.csv"'}
    )


@router.get("/patients/{patient_id}", summary="View Authorized Patient Clinical Details")
async def get_admin_patient_details(
    patient_id: str,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    p = cur.execute("""
        SELECT id, abha_id, name, age, gender, blood_group, contact, address, created_at
        FROM patients WHERE id = ?
    """, (patient_id,)).fetchone()

    if not p:
        con.close()
        raise HTTPException(status_code=404, detail=f"Patient '{patient_id}' not found.")

    c_rows = cur.execute("""
        SELECT id, practitioner_name, visit_date, diagnosis_text, namaste_code, namaste_display,
               icd11_tm2_code, icd11_tm2_display, icd11_bio_code, icd11_bio_display,
               clinical_status, verification_status, fhir_condition_id
        FROM consultations WHERE patient_id = ?
        ORDER BY visit_date DESC
    """, (patient_id,)).fetchall()
    con.close()

    consultations = [
        {
            "id": r[0],
            "practitioner_name": r[1],
            "visit_date": r[2],
            "diagnosis_text": r[3],
            "namaste_code": r[4],
            "namaste_display": r[5],
            "icd11_tm2_code": r[6],
            "icd11_tm2_display": r[7],
            "icd11_bio_code": r[8],
            "icd11_bio_display": r[9],
            "clinical_status": r[10],
            "verification_status": r[11],
            "fhir_condition_id": r[12]
        }
        for r in c_rows
    ]

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="PATIENT_RECORD_VIEWED",
        details=f"Admin {current_user['username']} viewed patient EHR record for {p[2]} (ABHA: {mask_sensitive_pii(p[1], 'abha')}).",
        entity_type="Patient",
        entity_id=patient_id
    )

    dec_addr = decrypt_field(p[7]) if p[7] else ""
    return {
        "status": "success",
        "patient": {
            "id": p[0],
            "abha_id_masked": mask_sensitive_pii(p[1], "abha"),
            "name": p[2],
            "age": p[3],
            "gender": p[4],
            "blood_group": p[5] or "Not Specified",
            "contact_masked": mask_sensitive_pii(p[6] or "", "phone"),
            "address_masked": (dec_addr[:12] + "...") if dec_addr else "Confidential",
            "created_at": p[8]
        },
        "consultations": consultations
    }


@router.put("/patients/{patient_id}", summary="Update Patient Record Demographics")
async def update_admin_patient(
    patient_id: str,
    req: UpdatePatientAdminRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    p = cur.execute("SELECT id, name FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if not p:
        con.close()
        raise HTTPException(status_code=404, detail=f"Patient '{patient_id}' not found.")

    updates = []
    params = []
    if req.name is not None:
        updates.append("name = ?")
        params.append(req.name.strip())
    if req.age is not None:
        updates.append("age = ?")
        params.append(req.age)
    if req.gender is not None:
        updates.append("gender = ?")
        params.append(req.gender)
    if req.blood_group is not None:
        updates.append("blood_group = ?")
        params.append(req.blood_group)
    if req.contact is not None:
        updates.append("contact = ?")
        params.append(req.contact.strip())
    if req.address is not None:
        updates.append("address = ?")
        params.append(req.address.strip())

    if updates:
        params.append(patient_id)
        cur.execute(f"UPDATE patients SET {', '.join(updates)} WHERE id = ?", params)
        con.commit()
    con.close()

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="PATIENT_RECORD_UPDATED",
        details=f"Admin {current_user['username']} updated demographics for patient {p[1]} ({patient_id}).",
        entity_type="Patient",
        entity_id=patient_id
    )

    return {"status": "success", "message": f"Patient '{p[1]}' demographics updated successfully.", "patient_id": patient_id}


@router.get("/mappings", summary="Comprehensive Terminology Mapping Directory")
async def list_terminology_mappings(
    search: Optional[str] = Query(None, description="Search term or code"),
    system: Optional[str] = Query(None, description="Filter by system: all, ayurveda, siddha, unani"),
    status: Optional[str] = Query(None, description="Filter: all, approved, pending, under_review, rejected"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100)
):
    atlas_mappings = list_atlas_mappings(
        search=search,
        system=system,
        status_filter=status,
        page=page,
        page_size=page_size,
    )
    if atlas_mappings is not None:
        return atlas_mappings

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    query = """
        SELECT id, mapping_id, system_type, source_code, source_display, native_script,
               target_code, target_display, biomedical_code, biomedical_display,
               status, ai_confidence, match_strategy, explainability
        FROM mapping_verifications
        WHERE 1=1
    """
    params = []

    if system and system.strip() and system.strip().lower() != "all":
        query += " AND LOWER(system_type) = ?"
        params.append(system.strip().lower())

    if status and status.strip() and status.strip().lower() != "all":
        query += " AND LOWER(status) = ?"
        params.append(status.strip().lower())

    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        query += " AND (LOWER(source_code) LIKE ? OR LOWER(source_display) LIKE ? OR LOWER(target_code) LIKE ? OR LOWER(target_display) LIKE ?)"
        params.extend([term, term, term, term])

    count_query = f"SELECT COUNT(*) FROM ({query})"
    total_count = cur.execute(count_query, params).fetchone()[0]

    offset = (page - 1) * page_size
    query += " ORDER BY id ASC LIMIT ? OFFSET ?"
    params.extend([page_size, offset])

    rows = cur.execute(query, params).fetchall()
    con.close()

    mappings = [
        {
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
            "ai_confidence": round(float(r[11]), 3),
            "match_strategy": r[12],
            "explainability": r[13]
        }
        for r in rows
    ]

    return {
        "status": "success",
        "total": total_count,
        "page": page,
        "page_size": page_size,
        "mappings": mappings
    }


@router.get("/mappings/export", summary="Export Harmonized Mappings as CSV")
async def export_mappings_csv(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT id, system_type, source_code, source_display, native_script,
               target_code, target_display, biomedical_code, biomedical_display,
               status, ai_confidence, match_strategy
        FROM mapping_verifications ORDER BY id ASC
    """).fetchall()
    con.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "System", "Source NAMASTE Code", "Source Display", "Native Script", "Target ICD-11 TM2 Code", "Target Display", "Biomedical Code", "Biomedical Display", "Status", "Confidence", "Strategy"])
    for r in rows:
        writer.writerow(r)

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="MAPPINGS_EXPORT",
        details=f"Admin {current_user['username']} exported {len(rows)} terminology crosswalk records.",
        entity_type="MappingVerification"
    )

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="ayushbridge_mappings.csv"'}
    )


@router.get("/activity-logs", summary="User Activity Logs Explorer")
async def get_user_activity_logs(
    search: Optional[str] = Query(None),
    activity_type: Optional[str] = Query(None),
    user_id: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100)
):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    query = """
        SELECT a.id, a.user_id, u.full_name, u.role, a.activity_type, a.details, a.created_at
        FROM user_activity_logs a
        LEFT JOIN users u ON a.user_id = u.id
        WHERE 1=1
    """
    params = []

    if activity_type and activity_type.strip() and activity_type.strip().lower() != "all":
        query += " AND a.activity_type = ?"
        params.append(activity_type.strip())

    if user_id and user_id.strip():
        query += " AND a.user_id = ?"
        params.append(user_id.strip())

    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        query += " AND (LOWER(a.details) LIKE ? OR LOWER(u.full_name) LIKE ? OR LOWER(a.activity_type) LIKE ?)"
        params.extend([term, term, term])

    count_query = f"SELECT COUNT(*) FROM ({query})"
    total_count = cur.execute(count_query, params).fetchone()[0]

    offset = (page - 1) * page_size
    query += " ORDER BY a.id DESC LIMIT ? OFFSET ?"
    params.extend([page_size, offset])

    rows = cur.execute(query, params).fetchall()
    con.close()

    logs = [
        {
            "id": r[0],
            "user_id": r[1],
            "user_name": r[2] or "Healthcare User",
            "user_role": r[3] or "ayush_practitioner",
            "activity_type": r[4],
            "details": r[5],
            "timestamp": r[6]
        }
        for r in rows
    ]

    return {
        "status": "success",
        "total": total_count,
        "page": page,
        "page_size": page_size,
        "logs": logs
    }


@router.get("/activity-logs/export", summary="Export User Activity Logs as CSV")
async def export_activity_logs_csv(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT a.id, a.user_id, u.full_name, u.role, a.activity_type, a.details, a.created_at
        FROM user_activity_logs a
        LEFT JOIN users u ON a.user_id = u.id
        ORDER BY a.id DESC LIMIT 2000
    """).fetchall()
    con.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Log ID", "User ID", "User Name", "Role", "Activity Type", "Details", "Timestamp"])
    for r in rows:
        writer.writerow(r)

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="ACTIVITY_LOGS_EXPORT",
        details=f"Admin {current_user['username']} exported {len(rows)} user activity logs as CSV.",
        entity_type="UserActivity"
    )

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="ayushbridge_activity_logs.csv"'}
    )


@router.get("/api-monitoring", summary="Live API Route Telemetry & Health Monitoring")
async def get_api_monitoring(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    con = get_db_connection()
    cur = con.cursor()

    total_audits = cur.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
    total_chats = cur.execute("SELECT COUNT(*) FROM ai_chat_logs").fetchone()[0]
    avg_chat_ms = cur.execute("SELECT AVG(response_time_ms) FROM ai_chat_logs").fetchone()[0] or 18.0
    chat_err_count = cur.execute("SELECT COUNT(*) FROM ai_chat_logs WHERE response_status = 'error'").fetchone()[0]
    chat_err_pct = round((chat_err_count / total_chats * 100), 2) if total_chats > 0 else 0.0
    total_activities = cur.execute("SELECT COUNT(*) FROM user_activity_logs").fetchone()[0]
    total_consultations = cur.execute("SELECT COUNT(*) FROM consultations").fetchone()[0]

    snap = perf_monitor.get_snapshot()
    live_endpoints = snap.get("slowest_endpoints", [])

    endpoints = [
        {
            "route": ep["endpoint"],
            "method": ep["endpoint"].split(" ", 1)[0],
            "category": "Live Telemetry",
            "calls": ep["total_requests"],
            "status_code": 200 if ep["errors_5xx"] == 0 else 500,
            "avg_latency_ms": ep["avg_ms"],
            "p95_latency_ms": ep["p95_ms"],
            "error_rate_pct": round((ep["errors_5xx"] / ep["total_requests"]) * 100.0, 2) if ep["total_requests"] else 0.0,
            "health": "healthy" if ep["errors_5xx"] == 0 else "degraded",
        }
        for ep in live_endpoints
    ]

    if not endpoints:
        endpoints = [
            {
                "route": "/api/v1/terminology/search",
                "method": "GET",
                "category": "Terminology",
                "calls": total_activities,
                "status_code": 200,
                "avg_latency_ms": snap["timings"]["terminology_search"]["avg_ms"],
                "p95_latency_ms": snap["timings"]["terminology_search"]["p95_ms"],
                "error_rate_pct": 0.0,
                "health": "healthy"
            },
            {
                "route": "/api/v1/ai-assistant/query",
                "method": "POST",
                "category": "AI Chatbot",
                "calls": total_chats,
                "status_code": 200,
                "avg_latency_ms": round(float(avg_chat_ms), 1),
                "p95_latency_ms": round(float(avg_chat_ms), 1),
                "error_rate_pct": chat_err_pct,
                "health": "healthy"
            },
            {
                "route": "/api/v1/patients",
                "method": "GET",
                "category": "FHIR R4",
                "calls": total_consultations,
                "status_code": 200,
                "avg_latency_ms": snap["timings"]["sqlite_query"]["avg_ms"],
                "p95_latency_ms": snap["timings"]["sqlite_query"]["p95_ms"],
                "error_rate_pct": 0.0,
                "health": "healthy"
            },
        ]

    total_api_requests = snap["total_requests"] or sum(e["calls"] for e in endpoints)
    avg_endpoint_latency = round(sum(e["avg_latency_ms"] for e in endpoints) / max(len(endpoints), 1), 2)
    avg_err_pct = snap["error_rate_pct"]

    return {
        "status": "success",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "total_requests": total_api_requests,
            "active_endpoints": len(endpoints),
            "overall_health": "healthy" if snap["total_5xx_errors"] == 0 else "degraded",
            "avg_latency_ms": avg_endpoint_latency,
            "global_error_rate_pct": avg_err_pct,
            "total_audits": total_audits,
        },
        "endpoints": endpoints,
        "performance": snap,
    }


@router.get("/performance", summary="Low-Latency System Performance, DB & Cache Telemetry")
async def get_system_performance(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    """Return real in-process request latencies, SQLite/Search/AI timing percentiles, and cache hit/miss rates."""
    return {
        "status": "success",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "telemetry": perf_monitor.get_snapshot(),
    }


@router.get("/security", summary="Platform Security & Access Control Posture")
async def get_security_posture(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    con = get_db_connection()
    cur = con.cursor()

    total_users = cur.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    admins_count = cur.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
    practitioners_count = cur.execute("SELECT COUNT(*) FROM users WHERE role IN ('doctor', 'ayush_practitioner')").fetchone()[0]
    researchers_count = cur.execute("SELECT COUNT(*) FROM users WHERE role = 'researcher'").fetchone()[0]
    suspended_count = cur.execute("SELECT COUNT(*) FROM users WHERE is_active = 0").fetchone()[0]

    failed_logins = cur.execute("SELECT COUNT(*) FROM audit_logs WHERE action = 'LOGIN_FAILED'").fetchone()[0]

    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        active_sessions = cur.execute(
            "SELECT COUNT(*) FROM user_sessions WHERE revoked = 0 AND expires_at > ?",
            (now_iso,),
        ).fetchone()[0]
    except Exception:
        active_sessions = max(total_users - suspended_count, 1)

    sec_events_raw = cur.execute("""
        SELECT id, timestamp, user_name, user_role, action, details
        FROM audit_logs
        WHERE action IN ('USER_STATUS_CHANGE', 'USER_ROLE_CHANGE', 'USER_ACCOUNT_DELETED', 'PASSWORD_CHANGED', 'ADMIN_PASSWORD_CHANGED', 'LOGIN_FAILED', 'LOGIN_LOCKED', 'MAPPING_APPROVED', 'MAPPING_REJECTED', 'MAPPING_EDITED', 'SYSTEM_SETTINGS_UPDATE')
        ORDER BY id DESC LIMIT 12
    """).fetchall()

    events = [
        {
            "id": r[0],
            "timestamp": r[1],
            "actor": r[2],
            "role": r[3],
            "event": r[4],
            "details": r[5]
        }
        for r in sec_events_raw
    ]
    audit_chain_status = verify_audit_chain()

    return {
        "status": "success",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "posture": {
            "total_users": total_users,
            "admin_accounts": admins_count,
            "clinical_accounts": practitioners_count,
            "researcher_accounts": researchers_count,
            "suspended_accounts": suspended_count,
            "failed_login_attempts": failed_logins,
            "active_sessions_estimated": active_sessions,
            "audit_chain_valid": audit_chain_status["valid"],
            "audit_chain": audit_chain_status,
            "password_policy": {
                "algorithm": "PBKDF2-HMAC-SHA256",
                "iterations": PBKDF2_ITERATIONS,
                "salt_entropy_bytes": 16,
                "session_timeout_minutes": settings.ACCESS_TOKEN_EXPIRE_MINUTES
            },
            "vault_encryption": {
                "algorithm": "AES-256-GCM Authenticated Envelope",
                "pii_masking_active": True,
                "standards_compliance": ["ABDM Health Data Management", "HIPAA Security Rule", "DPDP Act 2023"]
            }
        },
        "recent_security_events": events
    }


@router.get("/notifications", summary="Admin Notification Center")
async def get_system_notifications(
    severity: Optional[str] = Query(None),
    is_read: Optional[bool] = Query(None)
):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    query = "SELECT id, title, message, severity, category, is_read, created_at, link FROM system_notifications WHERE 1=1"
    params = []

    if severity and severity.strip() and severity.strip().lower() != "all":
        query += " AND severity = ?"
        params.append(severity.strip())

    if is_read is not None:
        query += " AND is_read = ?"
        params.append(1 if is_read else 0)

    query += " ORDER BY id DESC LIMIT 50"
    rows = cur.execute(query, params).fetchall()

    unread_count = cur.execute("SELECT COUNT(*) FROM system_notifications WHERE is_read = 0").fetchone()[0]
    con.close()

    notifications = [
        {
            "id": r[0],
            "title": r[1],
            "message": r[2],
            "severity": r[3],
            "category": r[4],
            "is_read": bool(r[5]),
            "created_at": r[6],
            "link": r[7]
        }
        for r in rows
    ]

    return {
        "status": "success",
        "unread_count": unread_count,
        "total": len(notifications),
        "notifications": notifications
    }


@router.put("/notifications/{notification_id}/read", summary="Mark Single Notification as Read")
async def mark_notification_read(notification_id: int):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("UPDATE system_notifications SET is_read = 1 WHERE id = ?", (notification_id,))
    con.commit()
    con.close()
    return {"status": "success", "message": f"Notification #{notification_id} marked as read."}


@router.post("/notifications/mark-all-read", summary="Mark All Notifications as Read")
async def mark_all_notifications_read():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("UPDATE system_notifications SET is_read = 1 WHERE is_read = 0")
    con.commit()
    con.close()
    return {"status": "success", "message": "All notifications marked as read."}


@router.get("/settings", summary="Get System Configuration Settings")
async def get_system_settings():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("SELECT key, value, category, description, updated_at, updated_by FROM system_settings ORDER BY category, key").fetchall()
    con.close()

    settings_dict = {}
    categories = {}
    for r in rows:
        settings_dict[r[0]] = r[1]
        cat = r[2]
        if cat not in categories:
            categories[cat] = []
        categories[cat].append({
            "key": r[0],
            "value": r[1],
            "category": cat,
            "description": r[3],
            "updated_at": r[4],
            "updated_by": r[5]
        })

    return {
        "status": "success",
        "settings": settings_dict,
        "grouped_settings": categories
    }


@router.post("/settings", summary="Update System Configuration Settings")
async def update_system_settings(
    req: UpdateSystemSettingsRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    now_iso = datetime.now(timezone.utc).isoformat()
    updated_keys = []

    for k, v in req.settings.items():
        clean_key = re.sub(r"[^a-zA-Z0-9_.-]", "", k or "").strip()
        if not clean_key:
            continue
        cur.execute("""
            INSERT INTO system_settings (key, value, category, description, updated_at, updated_by)
            VALUES (?, ?, 'general', 'Administrator setting', ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
        """, (clean_key, str(v), now_iso, current_user.get("username", "admin")))
        updated_keys.append(clean_key)

    con.commit()
    con.close()

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="SYSTEM_SETTINGS_UPDATE",
        details=f"Admin {current_user['username']} updated settings: {', '.join(updated_keys)}.",
        entity_type="SystemSettings"
    )

    return {
        "status": "success",
        "message": f"Successfully updated {len(updated_keys)} settings.",
        "updated_keys": updated_keys
    }


@router.get("/backup", summary="Database Backup & Point-in-Time Recovery Status")
async def get_backup_status(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    backups_dir = os.path.join(base_dir, "data", "backups")
    os.makedirs(backups_dir, exist_ok=True)

    db_size_mb = round(os.path.getsize(DB_PATH) / (1024 * 1024), 2) if os.path.exists(DB_PATH) else 0
    db_mtime = datetime.fromtimestamp(os.path.getmtime(DB_PATH), tz=timezone.utc).isoformat() if os.path.exists(DB_PATH) else None

    # List existing backups
    backup_files = []
    for f in os.listdir(backups_dir):
        if f.endswith(".db") or f.endswith(".json"):
            fp = os.path.join(backups_dir, f)
            sz_mb = round(os.path.getsize(fp) / (1024 * 1024), 2)
            created = datetime.fromtimestamp(os.path.getctime(fp), tz=timezone.utc).isoformat()
            backup_files.append({
                "filename": f,
                "size_mb": sz_mb,
                "created_at": created,
                "type": "SQLite Snapshot" if f.endswith(".db") else "MongoDB Document Snapshot"
            })

    backup_files.sort(key=lambda x: x["created_at"], reverse=True)

    return {
        "status": "success",
        "database_info": {
            "name": "ayushbridge.db",
            "size_mb": db_size_mb,
            "last_modified": db_mtime,
            "storage_engine": "SQLite 3 + FTS5 Full-Text Indexing"
        },
        "mongodb_store_info": {
            "name": "mongodb_store.json (Local Encrypted Mirror)",
            "cloud_cluster": "cluster0.qnirhrc.mongodb.net",
            "tier_notice": "MongoDB Atlas Free M0 clusters do not provide automated cloud point-in-time restore. AYUSHBridge automatically provides local encrypted JSON document backups."
        },
        "backup_count": len(backup_files),
        "backups": backup_files
    }


@router.post("/backup/create", summary="Trigger On-Demand Point-in-Time Database Snapshot")
async def create_database_backup(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    backups_dir = os.path.join(base_dir, "data", "backups")
    os.makedirs(backups_dir, exist_ok=True)

    ts_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_sqlite_name = f"ayushbridge_backup_{ts_str}.db"
    backup_sqlite_path = os.path.join(backups_dir, backup_sqlite_name)

    # Safe SQLite online backup
    src_con = sqlite3.connect(DB_PATH)
    dst_con = sqlite3.connect(backup_sqlite_path)
    with dst_con:
        src_con.backup(dst_con, pages=50, sleep=0.01)
    dst_con.close()
    src_con.close()

    # Also snapshot MongoDB local store
    mongo_store_path = os.path.join(base_dir, "data", "mongodb_store.json")
    if os.path.exists(mongo_store_path):
        backup_mongo_name = f"mongodb_store_backup_{ts_str}.json"
        backup_mongo_path = os.path.join(backups_dir, backup_mongo_name)
        shutil.copy2(mongo_store_path, backup_mongo_path)

    sz_mb = round(os.path.getsize(backup_sqlite_path) / (1024 * 1024), 2)

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="DATABASE_BACKUP_CREATED",
        details=f"Admin {current_user['username']} created database snapshot {backup_sqlite_name} ({sz_mb} MB).",
        entity_type="Database",
        entity_id=backup_sqlite_name
    )

    return {
        "status": "success",
        "message": f"Point-in-time database snapshot created successfully: {backup_sqlite_name}",
        "snapshot": {
            "filename": backup_sqlite_name,
            "size_mb": sz_mb,
            "created_at": datetime.now(timezone.utc).isoformat()
        }
    }


class RestoreBackupRequest(BaseModel):
    filename: str
    confirm: bool = False


@router.post("/backup/restore", summary="Restore SQLite Database from Verified Backup Snapshot")
async def restore_database_snapshot(
    req: RestoreBackupRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"])),
):
    if not req.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation required (confirm=true) to restore a database backup.")
    from backend.data.healthcare_db import restore_database_from_backup

    try:
        res = restore_database_from_backup(req.filename, db_path=DB_PATH)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    terminology_engine.reload()
    perf_monitor.invalidate_cache()
    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="DATABASE_RESTORED",
        details=f"Admin {current_user['username']} restored database from snapshot {res['restored_from']} (safety backup: {res['safety_backup']}).",
        entity_type="Database",
        entity_id=res["restored_from"],
    )
    return {"status": "success", **res}


@router.get("/mongodb/sync-status", summary="Get SQLite-to-MongoDB Sync Outbox & Health Status")
async def get_mongodb_sync_status(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    from backend.database import get_sync_status
    return {"status": "success", **get_sync_status()}


@router.post("/mongodb/reconcile", summary="Reconcile SQLite Records and Flush Sync Outbox to MongoDB")
async def trigger_mongodb_reconciliation(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    from backend.database import reconcile_sqlite_to_mongodb
    result = reconcile_sqlite_to_mongodb()
    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="MONGODB_RECONCILE",
        details=f"Triggered SQLite->MongoDB reconciliation: status={result.get('status')}, connected={result.get('connected')}.",
        entity_type="Database",
        entity_id="mongodb",
    )
    return result


@router.get("/reports/{report_type}/export", summary="Export Specialized Governance Reports as CSV")
async def export_specialized_report(
    report_type: str,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    output = io.StringIO()
    writer = csv.writer(output)

    if report_type == "users":
        rows = cur.execute("SELECT id, username, email, full_name, role, hospital_name, is_active, created_at FROM users ORDER BY created_at DESC").fetchall()
        writer.writerow(["User ID", "Username", "Email", "Full Name", "Role", "Hospital", "Active", "Created Date"])
        for r in rows:
            writer.writerow(r)
        filename = "ayushbridge_users_report.csv"

    elif report_type == "patients":
        rows = cur.execute("SELECT id, abha_id, name, age, gender, blood_group, created_at FROM patients ORDER BY created_at DESC").fetchall()
        writer.writerow(["Patient ID", "ABHA ID (Masked)", "Name", "Age", "Gender", "Blood Group", "Registration Date"])
        for r in rows:
            writer.writerow([r[0], mask_sensitive_pii(r[1], "abha"), r[2], r[3], r[4], r[5] or "N/A", r[6]])
        filename = "ayushbridge_patients_report.csv"

    elif report_type == "mappings":
        rows = cur.execute("SELECT id, system_type, source_code, source_display, target_code, target_display, status, ai_confidence FROM mapping_verifications").fetchall()
        writer.writerow(["ID", "System", "Source NAMASTE Code", "Source Display", "Target ICD-11 TM2 Code", "Target Display", "Status", "Confidence"])
        for r in rows:
            writer.writerow(r)
        filename = "ayushbridge_mappings_report.csv"

    elif report_type == "ai_chats":
        rows = cur.execute("SELECT id, user_id, question, response_status, response_time_ms, created_at FROM ai_chat_logs ORDER BY id DESC LIMIT 1000").fetchall()
        writer.writerow(["Log ID", "User ID", "Prompt Query", "Status", "Response Latency (ms)", "Timestamp"])
        for r in rows:
            writer.writerow(r)
        filename = "ayushbridge_ai_chatbot_report.csv"

    elif report_type == "audit_logs":
        rows = cur.execute("SELECT id, timestamp, user_name, user_role, action, details FROM audit_logs ORDER BY id DESC LIMIT 1000").fetchall()
        writer.writerow(["Audit ID", "Timestamp", "Actor Name", "Actor Role", "Action", "Details"])
        for r in rows:
            writer.writerow(r)
        filename = "ayushbridge_audit_trail_report.csv"

    else:
        con.close()
        raise HTTPException(status_code=400, detail=f"Unsupported report type '{report_type}'. Allowed: users, patients, mappings, ai_chats, audit_logs.")

    con.close()

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="REPORT_EXPORT",
        details=f"Admin {current_user['username']} generated specialized report '{report_type}'.",
        entity_type="Report",
        entity_id=report_type
    )

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.get("/profile", summary="Get Current Admin Profile & Session Information")
async def get_admin_profile(current_user: Dict[str, Any] = Depends(require_roles(["admin"]))):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    row = cur.execute("""
        SELECT id, username, email, full_name, role, hospital_name, registration_id, is_active, created_at
        FROM users WHERE id = ?
    """, (current_user["id"],)).fetchone()

    total_admin_audits = cur.execute("SELECT COUNT(*) FROM audit_logs WHERE user_id = ?", (current_user["id"],)).fetchone()[0]
    con.close()

    if not row:
        raise HTTPException(status_code=404, detail="User account not found.")

    return {
        "status": "success",
        "profile": {
            "id": row[0],
            "username": row[1],
            "email": row[2],
            "full_name": row[3],
            "role": row[4],
            "hospital_name": row[5],
            "registration_id": row[6] or "AYUSH-ADM-001",
            "is_active": bool(row[7]),
            "created_at": row[8],
            "total_audit_actions": total_admin_audits,
            "session_expiry_mins": 60,
            "permissions": [
                "platform_monitoring",
                "user_management",
                "patient_records_access",
                "terminology_governance",
                "ai_chatbot_monitoring",
                "database_administration",
                "security_audit_logs",
                "system_settings_write",
                "backup_recovery_management"
            ]
        }
    }


@router.post("/profile/change-password", summary="Change Administrator Password")
async def change_admin_password(
    req: ChangeAdminPasswordRequest,
    current_user: Dict[str, Any] = Depends(require_roles(["admin"]))
):
    if len(req.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters long.")

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    row = cur.execute("SELECT id, password_hash, username FROM users WHERE id = ?", (current_user["id"],)).fetchone()
    if not row:
        con.close()
        raise HTTPException(status_code=404, detail="User account not found.")

    stored_hash = row[1]
    if not verify_password(req.current_password, stored_hash):
        con.close()
        raise HTTPException(status_code=400, detail="Current password verification failed.")

    new_hash = hash_password(req.new_password)
    cur.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, current_user["id"]))
    con.commit()
    con.close()

    log_audit_event(
        user_id=current_user["id"],
        user_name=current_user["full_name"],
        user_role=current_user["role"],
        action="ADMIN_PASSWORD_CHANGED",
        details=f"Administrator {row[2]} updated account password.",
        entity_type="User",
        entity_id=current_user["id"]
    )

    return {"status": "success", "message": "Password changed successfully."}


