"""
AYUSHBridge Grounded Clinical Terminology Assistant
Performs dynamic Retrieval-Augmented Generation (RAG) strictly bounded to:
- 7,358 NAMASTE Morbidity Codes (Ayurveda, Siddha, Unani)
- 1,120 WHO ICD-11 Chapter 26 (Traditional Medicine Module 2 - TM2) concepts
- Verified crosswalks and modern biomedical ICD-11 MMS codes
- HL7 FHIR R4 & NRCES India Digital Health Condition StructureDefinitions

Zero hardcoded condition shortcuts: All answers are dynamically synthesized from database retrieval.
Persistent conversation history: Saved to ai_chat_sessions & ai_chat_logs with strict user isolation.
"""

import re
import time
import json
import threading
import uuid
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.config import settings
from backend.data.healthcare_db import DB_PATH, get_db_connection
from backend.services.document_reader import (
    delete_document_by_id,
    list_documents,
    save_and_process_document,
)
from backend.services.local_slm_service import (
    run_local_slm_pipeline,
    stream_answer_chunks,
)
from backend.services.perf_monitor import perf_monitor
from backend.services.terminology_engine import terminology_engine
from backend.services.assistant_store import (
    check_ai_rate_limit,
    get_ai_runtime_settings,
    mirror_chat_message_to_atlas,
    resolve_smart_navigation,
    sanitize_ai_text,
    save_ai_feedback_record,
)
from backend.services.security import get_optional_current_user, get_current_user, log_user_activity

router = APIRouter(
    prefix="/ai-assistant",
    tags=["AYUSHBridge AI Assistant"],
    dependencies=[Depends(get_current_user)],
)

CLINICAL_DISCLAIMER = (
    "AYUSHBridge AI provides terminology & interoperability guidance only. "
    "It does not diagnose conditions, prescribe medicines, or replace qualified clinicians."
)


class AssistantQuery(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    session_id: Optional[str] = None
    context_code: Optional[str] = ""
    current_view: Optional[str] = ""
    context_mapping: Optional[Dict[str, Any]] = None
    learning_mode: bool = False
    regenerate: bool = False
    patient_id: Optional[str] = None
    document_ids: Optional[List[str]] = None
    include_web_info: bool = True


class SuggestedConcept(BaseModel):
    system: str
    namaste_code: str
    namaste_display: str
    native_script: Optional[str] = None
    tm2_code: str
    tm2_display: str
    biomedical: str
    definition: Optional[str] = None
    similarity_score: float = 1.0
    verification_status: Optional[str] = None


class AssistantResponse(BaseModel):
    answer: str
    grounding_source: str
    retrieved_concepts_count: int
    suggested_codes: List[Dict[str, Any]]
    references: List[str]
    session_id: str
    response_time_ms: int
    status: str = "success"
    chat_log_id: Optional[int] = None
    navigation_actions: List[Dict[str, str]] = []
    token_usage: Optional[Dict[str, int]] = None
    mapping_explanations: List[Dict[str, Any]] = []
    web_sources: List[Dict[str, str]] = []
    analyzed_documents: List[Dict[str, Any]] = []
    disclaimer: str = CLINICAL_DISCLAIMER


class ChatSessionItem(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int = 0


class ChatLogItem(BaseModel):
    id: int
    session_id: str
    question: str
    response: str
    retrieved_concepts: Optional[List[str]] = None
    retrieved_codes: Optional[List[str]] = None
    suggested_codes: Optional[List[Dict[str, Any]]] = None
    response_status: str
    response_time_ms: int
    created_at: str


class CreateSessionRequest(BaseModel):
    title: Optional[str] = None


class RenameSessionRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=100)


class FeedbackRequest(BaseModel):
    session_id: str
    chat_log_id: Optional[int] = None
    rating: str = Field(..., pattern="^(helpful|not_helpful)$")
    comment: Optional[str] = ""


SUGGESTED_QUESTIONS = [
    {
        "id": 1,
        "question": "What is the TM2 code for Shaqiqa?",
        "category": "Unani & ICD-11 TM2",
        "system": "Unani"
    },
    {
        "id": 2,
        "question": "Explain Amavata in Ayurveda.",
        "category": "Ayurveda Morbidity",
        "system": "Ayurveda"
    },
    {
        "id": 3,
        "question": "How is Amavata dual-coded?",
        "category": "Dual Coding",
        "system": "Ayurveda"
    },
    {
        "id": 4,
        "question": "What is ICD-11 TM2?",
        "category": "WHO Standards",
        "system": "WHO"
    },
    {
        "id": 5,
        "question": "Explain Kalancakappatai in Siddha.",
        "category": "Siddha Morbidity",
        "system": "Siddha"
    },
    {
        "id": 6,
        "question": "Find the corresponding NAMASTE and ICD-11 TM2 terminology.",
        "category": "Crosswalk Search",
        "system": "General"
    },
    {
        "id": 7,
        "question": "Explain how FHIR R4 represents a clinical condition.",
        "category": "ABDM / FHIR R4",
        "system": "FHIR"
    }
]


def _fetch_recent_session_turns(session_id: Optional[str], user_id: str, limit: int = 4) -> List[Dict[str, str]]:
    """Load recent user-isolated turns for multi-turn Local SLM context."""
    if not session_id or session_id == "default":
        return []
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    sess_row = cur.execute("SELECT user_id FROM ai_chat_sessions WHERE id = ?", (session_id,)).fetchone()
    if sess_row and sess_row[0] != user_id:
        con.close()
        return []
    rows = cur.execute("""
        SELECT question, response
        FROM ai_chat_logs
        WHERE session_id = ? AND user_id = ?
        ORDER BY id DESC
        LIMIT ?
    """, (session_id, user_id, limit)).fetchall()
    con.close()
    return [{"question": r[0], "response": r[1]} for r in reversed(rows)]


@router.get("/suggested-questions", summary="Get Pre-configured Clinical Prompts")
async def get_suggested_questions():
    """Returns official curated suggested questions covering Ayurveda, Siddha, Unani, and FHIR."""
    return SUGGESTED_QUESTIONS


@router.get("/sessions", response_model=List[ChatSessionItem], summary="List User Chat Sessions")
async def list_chat_sessions(current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)):
    """Retrieve chat sessions belonging to the authenticated user."""
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT s.id, s.title, s.created_at, s.updated_at,
               (SELECT COUNT(*) FROM ai_chat_logs l WHERE l.session_id = s.id) as msg_count
        FROM ai_chat_sessions s
        WHERE s.user_id = ?
        ORDER BY s.updated_at DESC
    """, (user_id,)).fetchall()
    con.close()

    return [
        ChatSessionItem(
            id=r[0],
            title=r[1],
            created_at=r[2],
            updated_at=r[3],
            message_count=r[4]
        )
        for r in rows
    ]


@router.post("/sessions", response_model=ChatSessionItem, summary="Create New Chat Session")
async def create_chat_session(
    req: CreateSessionRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
):
    """Create a new conversational session for the authenticated user."""
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    session_id = f"sess-{uuid.uuid4().hex[:10]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    title = req.title.strip() if req.title and req.title.strip() else f"Consultation {datetime.now(timezone.utc).strftime('%b %d, %H:%M')}"

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
        INSERT INTO ai_chat_sessions (id, user_id, title, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
    """, (session_id, user_id, title, now_iso, now_iso))
    con.commit()
    con.close()

    return ChatSessionItem(
        id=session_id,
        title=title,
        created_at=now_iso,
        updated_at=now_iso,
        message_count=0
    )


@router.get("/history", response_model=List[ChatLogItem], summary="List Recent Chatbot History")
async def get_recent_history(
    limit: int = Query(20, ge=1, le=100),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
):
    """Retrieve recent chat interactions strictly isolated to the calling user."""
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT id, session_id, question, response, retrieved_concepts, retrieved_codes,
               response_status, response_time_ms, created_at
        FROM ai_chat_logs
        WHERE user_id = ?
        ORDER BY id DESC
        LIMIT ?
    """, (user_id, limit)).fetchall()
    con.close()

    items = []
    for r in rows:
        try:
            concepts = json.loads(r[4]) if r[4] else []
        except Exception:
            concepts = [r[4]] if r[4] else []
        try:
            codes = json.loads(r[5]) if r[5] else []
        except Exception:
            codes = [r[5]] if r[5] else []

        items.append(ChatLogItem(
            id=r[0],
            session_id=r[1] or "default",
            question=r[2],
            response=r[3],
            retrieved_concepts=concepts,
            retrieved_codes=codes,
            response_status=r[6],
            response_time_ms=r[7],
            created_at=r[8]
        ))
    return items


@router.get("/history/{session_id}", response_model=List[ChatLogItem], summary="Get Chat Session Conversation History")
async def get_session_history(
    session_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=200),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
):
    """Retrieve paginated query turns for a specific chat session with user access verification."""
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    # Verify session ownership
    sess_row = cur.execute("SELECT id, user_id FROM ai_chat_sessions WHERE id = ?", (session_id,)).fetchone()
    if sess_row and sess_row[1] != user_id:
        con.close()
        raise HTTPException(status_code=403, detail="Access denied. You do not own this chat session.")

    offset = (page - 1) * page_size
    rows = cur.execute("""
        SELECT id, session_id, question, response, retrieved_concepts, retrieved_codes,
               response_status, response_time_ms, created_at
        FROM ai_chat_logs
        WHERE session_id = ? AND (user_id = ? OR user_id IS NULL)
        ORDER BY id ASC
        LIMIT ? OFFSET ?
    """, (session_id, user_id, page_size, offset)).fetchall()
    con.close()

    items = []
    for r in rows:
        try:
            concepts = json.loads(r[4]) if r[4] else []
        except Exception:
            concepts = [r[4]] if r[4] else []
        try:
            codes = json.loads(r[5]) if r[5] else []
        except Exception:
            codes = [r[5]] if r[5] else []

        hydrated_cards = []
        for idx, code in enumerate(codes):
            rec = terminology_engine.get_by_namaste_code(code) if code else None
            if rec:
                bio_str = f"{rec.icd11_bio_code} ({rec.icd11_bio_display})" if rec.icd11_bio_code else "None"
                hydrated_cards.append({
                    "system": rec.system_type,
                    "namaste_code": rec.namaste_code,
                    "namaste_display": rec.namaste_display,
                    "tm2_code": rec.icd11_tm2_code,
                    "tm2_display": rec.icd11_tm2_display,
                    "biomedical": bio_str,
                })
            elif idx < len(concepts):
                hydrated_cards.append({
                    "system": "AYUSH",
                    "namaste_code": code,
                    "namaste_display": concepts[idx],
                    "tm2_code": "Registry",
                    "tm2_display": "Saved Turn Concept",
                    "biomedical": "",
                })

        items.append(ChatLogItem(
            id=r[0],
            session_id=r[1],
            question=r[2],
            response=r[3],
            retrieved_concepts=concepts,
            retrieved_codes=codes,
            suggested_codes=hydrated_cards,
            response_status=r[6],
            response_time_ms=r[7],
            created_at=r[8]
        ))
    return items


@router.delete("/history/{session_id}", summary="Delete Chat Session and History")
async def delete_chat_session(
    session_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
):
    """Delete a chat session and all its associated messages for the authenticated user."""
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    # Verify ownership
    sess_row = cur.execute("SELECT id, user_id FROM ai_chat_sessions WHERE id = ?", (session_id,)).fetchone()
    if not sess_row:
        # Also clean any loose logs with that session_id
        cur.execute("DELETE FROM ai_chat_logs WHERE session_id = ? AND user_id = ?", (session_id, user_id))
        con.commit()
        con.close()
        return {"status": "success", "message": f"Session '{session_id}' deleted."}

    if sess_row[1] != user_id:
        con.close()
        raise HTTPException(status_code=403, detail="Access denied. You do not own this chat session.")

    cur.execute("DELETE FROM ai_chat_logs WHERE session_id = ?", (session_id,))
    cur.execute("DELETE FROM ai_chat_sessions WHERE id = ?", (session_id,))
    con.commit()
    con.close()

    log_user_activity(user_id, "chat_session_deleted", f"Deleted chat session {session_id}")

    return {
        "status": "success",
        "message": f"Session '{session_id}' and all associated chat logs successfully deleted."
    }


@router.patch("/sessions/{session_id}", response_model=ChatSessionItem, summary="Rename Chat Session")
async def rename_chat_session(
    session_id: str,
    req: RenameSessionRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    """Rename a conversation owned by the authenticated user."""
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    clean_title = req.title.strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="Session title cannot be empty.")

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    sess_row = cur.execute(
        "SELECT id, user_id, created_at FROM ai_chat_sessions WHERE id = ?",
        (session_id,),
    ).fetchone()
    if not sess_row:
        con.close()
        raise HTTPException(status_code=404, detail="Chat session not found.")
    if sess_row[1] != user_id:
        con.close()
        raise HTTPException(status_code=403, detail="Access denied. You do not own this chat session.")

    now_iso = datetime.now(timezone.utc).isoformat()
    cur.execute(
        "UPDATE ai_chat_sessions SET title = ?, updated_at = ? WHERE id = ?",
        (clean_title, now_iso, session_id),
    )
    msg_count = cur.execute("SELECT COUNT(*) FROM ai_chat_logs WHERE session_id = ?", (session_id,)).fetchone()[0]
    con.commit()
    con.close()

    return ChatSessionItem(
        id=session_id,
        title=clean_title,
        created_at=sess_row[2],
        updated_at=now_iso,
        message_count=msg_count,
    )


@router.post("/feedback", summary="Submit Helpful / Not Helpful AI Feedback")
async def submit_ai_feedback(
    req: FeedbackRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    """Record user feedback on AI responses for quality monitoring."""
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    doc = save_ai_feedback_record(
        user_id=user_id,
        session_id=req.session_id,
        rating=req.rating,
        chat_log_id=req.chat_log_id,
        comment=req.comment or "",
    )
    log_user_activity(user_id, "ai_feedback", f"Rated AI response ({req.rating}) in session {req.session_id}")
    return {"status": "success", "feedback": doc}


def _enforce_ai_availability_and_quota(user_id: str) -> None:
    runtime = get_ai_runtime_settings()
    if not runtime["ai_assistant_enabled"]:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI Clinical Assistant is currently disabled by administrator settings.",
        )
    retry_after = check_ai_rate_limit(user_id)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded. Please wait {retry_after} seconds before sending another AI query.",
        )


def _persist_chat_turn(
    req: AssistantQuery,
    user_id: str,
    current_user: Optional[Dict[str, Any]],
    answer: str,
    grounding: str,
    status_label: str,
    elapsed_ms: int,
    suggested: List[Dict[str, Any]],
    token_usage: Optional[Dict[str, int]] = None,
) -> Tuple[str, int]:
    """Persist chat session & sanitized turn to SQLite and mirror to MongoDB Atlas."""
    raw_query = sanitize_ai_text(req.message.strip())
    safe_answer = sanitize_ai_text(answer)
    session_id = req.session_id
    now_iso = datetime.now(timezone.utc).isoformat()

    con = get_db_connection()
    cur = con.cursor()

    if not session_id or session_id == "default":
        recent_sess = cur.execute(
            "SELECT id FROM ai_chat_sessions WHERE user_id = ? ORDER BY updated_at DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        if recent_sess:
            session_id = recent_sess[0]
        else:
            session_id = f"sess-{uuid.uuid4().hex[:10]}"
            cur.execute(
                "INSERT INTO ai_chat_sessions (id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, user_id, raw_query[:40] + ("..." if len(raw_query) > 40 else ""), now_iso, now_iso),
            )
    else:
        exists = cur.execute("SELECT id, user_id, title FROM ai_chat_sessions WHERE id = ?", (session_id,)).fetchone()
        if exists and exists[1] != user_id:
            raise HTTPException(status_code=403, detail="Access denied. You do not own this chat session.")
        if not exists:
            cur.execute(
                "INSERT INTO ai_chat_sessions (id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, user_id, raw_query[:45] + ("..." if len(raw_query) > 45 else ""), now_iso, now_iso),
            )
        else:
            existing_title = (exists[2] or "").strip()
            existing_count = cur.execute("SELECT COUNT(*) FROM ai_chat_logs WHERE session_id = ?", (session_id,)).fetchone()[0]
            if existing_count == 0 and (not existing_title or existing_title.startswith("Consultation ")):
                next_title = raw_query[:45] + ("..." if len(raw_query) > 45 else "")
                cur.execute("UPDATE ai_chat_sessions SET title = ?, updated_at = ? WHERE id = ?", (next_title, now_iso, session_id))
            else:
                cur.execute("UPDATE ai_chat_sessions SET updated_at = ? WHERE id = ?", (now_iso, session_id))

    concepts_list = [s["namaste_display"] for s in suggested]
    codes_list = [s["namaste_code"] for s in suggested]
    cur.execute(
        """
        INSERT INTO ai_chat_logs
        (user_id, session_id, question, response, retrieved_concepts, retrieved_codes, response_status, response_time_ms, created_at, token_usage)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            session_id,
            raw_query,
            safe_answer,
            json.dumps(concepts_list),
            json.dumps(codes_list),
            status_label,
            elapsed_ms,
            now_iso,
            json.dumps(token_usage or {}),
        ),
    )
    chat_log_id = cur.lastrowid
    con.commit()

    log_user_activity(user_id, "ai_query", f"Queried AI Assistant: '{raw_query[:50]}'")

    u_name = current_user.get("full_name") or current_user.get("username", "Practitioner") if isinstance(current_user, dict) else "Practitioner"
    u_role = current_user.get("role", "ayush_practitioner") if isinstance(current_user, dict) else "ayush_practitioner"

    def _async_mirror_writes():
        try:
            from backend.services.mongodb_service import save_ai_assistant_interaction
            save_ai_assistant_interaction(
                session_id=session_id,
                user_id=user_id,
                user_name=u_name,
                user_role=u_role,
                question=raw_query,
                response=safe_answer,
                grounding_status=status_label,
                retrieval_algorithm="hybrid_fts5_trigram",
                response_time_ms=elapsed_ms,
                retrieved_concepts=suggested,
            )
        except Exception:
            pass

        mirror_chat_message_to_atlas(
            session_id=session_id,
            user_id=user_id,
            question=raw_query,
            answer=safe_answer,
            grounding_source=grounding,
            status_label=status_label,
            elapsed_ms=elapsed_ms,
            suggested_codes=suggested,
            token_usage=token_usage,
        )

    threading.Thread(target=_async_mirror_writes, daemon=True).start()

    return session_id, int(chat_log_id)


@router.get("/model-info", summary="Get Local SLM & Document OCR Runtime Info")
async def get_local_slm_info():
    """Report active database-trained Local SLM configuration, OCR engine, and web enrichment status."""
    return {
        "engine": "local_slm",
        "provider": settings.LOCAL_SLM_PROVIDER,
        "model": settings.LOCAL_SLM_MODEL,
        "gemini_enabled": False,
        "web_enrichment_enabled": settings.WEB_ENRICHMENT_ENABLED,
        "supported_document_formats": ["pdf", "png", "jpg", "jpeg", "webp", "bmp", "tiff"],
        "ocr_engine": "PyMuPDF + RapidOCR ONNX Runtime",
    }


@router.post("/upload-document", summary="Upload Patient PDF or Image for AI Assistant Reading")
async def upload_assistant_document(
    file: UploadFile = File(...),
    patient_id: Optional[str] = Form(default=None),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    tenant_id = (current_user.get("tenant_id") if isinstance(current_user, dict) else None) or "ten-community"
    role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"

    clean_pid = patient_id.strip() if patient_id and patient_id.strip() else None
    if clean_pid:
        con = get_db_connection()
        p_row = con.execute("SELECT id, tenant_id FROM patients WHERE id = ?", (clean_pid,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Patient '{clean_pid}' not found.")
        if role != "admin" and p_row[1] and p_row[1] != tenant_id:
            raise HTTPException(status_code=403, detail="Access denied. Patient belongs to another clinical tenant.")
        tenant_id = p_row[1] or tenant_id

    raw_bytes = await file.read()
    try:
        doc = save_and_process_document(
            filename=file.filename or "uploaded_report.pdf",
            raw_bytes=raw_bytes,
            content_type=file.content_type or "",
            tenant_id=tenant_id,
            user_id=user_id,
            patient_id=clean_pid,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    log_user_activity(user_id, "ai_document_uploaded", f"Uploaded {doc['filename']} for AI reading")
    return {"status": "success", "document": doc}


@router.get("/documents", summary="List Uploaded Patient PDFs & Images Available to AI Assistant")
async def list_assistant_documents(
    patient_id: Optional[str] = Query(default=None),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    tenant_id = (current_user.get("tenant_id") if isinstance(current_user, dict) else None) or "ten-community"
    role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"
    docs = list_documents(tenant_id=tenant_id, role=role, patient_id=patient_id, user_id=user_id, limit=30)
    return {"documents": docs, "total": len(docs)}


@router.delete("/documents/{doc_id}", summary="Delete Uploaded AI Document")
async def delete_assistant_document(
    doc_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    tenant_id = (current_user.get("tenant_id") if isinstance(current_user, dict) else None) or "ten-community"
    role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"
    try:
        deleted = delete_document_by_id(doc_id, tenant_id=tenant_id, role=role, user_id=user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found.")
    return {"status": "success", "deleted_id": doc_id}


@router.post("/query", response_model=AssistantResponse, summary="Local SLM Grounded Clinical Terminology Assistant Query")
async def assistant_query(
    req: AssistantQuery,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    start_time = time.perf_counter()
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    tenant_id = (current_user.get("tenant_id") if isinstance(current_user, dict) else None) or "ten-community"
    role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"
    _enforce_ai_availability_and_quota(user_id)

    raw_query = sanitize_ai_text(req.message.strip())
    history_turns = _fetch_recent_session_turns(req.session_id, user_id, limit=6)
    slm_result = await run_local_slm_pipeline(
        raw_query=raw_query,
        user_id=user_id,
        tenant_id=tenant_id,
        role=role,
        context_code=req.context_code or "",
        context_mapping=req.context_mapping,
        patient_id=req.patient_id,
        document_ids=req.document_ids,
        include_web_info=req.include_web_info,
        conversation_history=history_turns,
        learning_mode=req.learning_mode,
    )

    answer = slm_result["answer"]
    grounding = slm_result["grounding"]
    status_label = slm_result["status_label"]
    suggested = slm_result["suggested"]
    refs = slm_result["refs"]
    web_sources = slm_result["web_sources"]
    analyzed_documents = slm_result["analyzed_documents"]
    token_usage = slm_result["token_usage"]
    nav_actions = resolve_smart_navigation(raw_query)

    elapsed_ms = int((time.perf_counter() - start_time) * 1000)
    perf_monitor.record_ai((time.perf_counter() - start_time) * 1000.0)
    session_id, chat_log_id = _persist_chat_turn(
        req=req,
        user_id=user_id,
        current_user=current_user,
        answer=answer,
        grounding=grounding,
        status_label=status_label,
        elapsed_ms=elapsed_ms,
        suggested=suggested,
        token_usage=token_usage,
    )

    explanations = [
        {
            "namaste_code": item.get("namaste_code"),
            "namaste_display": item.get("namaste_display"),
            "tm2_code": item.get("tm2_code"),
            "tm2_display": item.get("tm2_display"),
            "biomedical": item.get("biomedical"),
            "confidence": item.get("similarity_score"),
            "confidence_tier": item.get("confidence_tier", "high"),
            "match_strategy": item.get("match_strategy", "hybrid_fts5"),
            "equivalence": item.get("equivalence", "equivalent"),
            "verification_status": item.get("verification_status", "unverified"),
            "provenance": item.get("provenance", "AYUSH-WHO-Crosswalk"),
            "rationale": item.get("explanation") or f"Matched '{item.get('namaste_display')}' to WHO TM2 {item.get('tm2_code')} via {item.get('match_strategy', 'local_slm')}.",
        }
        for item in suggested[:4]
    ]

    return AssistantResponse(
        answer=answer,
        grounding_source=grounding,
        retrieved_concepts_count=len(suggested),
        suggested_codes=suggested[:4],
        references=refs,
        session_id=session_id,
        response_time_ms=elapsed_ms,
        status=status_label,
        chat_log_id=chat_log_id,
        navigation_actions=nav_actions,
        token_usage=token_usage,
        mapping_explanations=explanations,
        web_sources=web_sources,
        analyzed_documents=analyzed_documents,
    )


@router.post("/stream", summary="Streaming Local SLM Clinical Assistant Query (SSE)")
async def assistant_stream(
    req: AssistantQuery,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    start_time = time.perf_counter()
    user_id = current_user["id"] if isinstance(current_user, dict) else "usr-001"
    tenant_id = (current_user.get("tenant_id") if isinstance(current_user, dict) else None) or "ten-community"
    role = (current_user.get("role") if isinstance(current_user, dict) else None) or "ayush_practitioner"
    _enforce_ai_availability_and_quota(user_id)

    raw_query = sanitize_ai_text(req.message.strip())
    history_turns = _fetch_recent_session_turns(req.session_id, user_id, limit=6)
    nav_actions = resolve_smart_navigation(raw_query)

    async def event_stream():
        slm_result = await run_local_slm_pipeline(
            raw_query=raw_query,
            user_id=user_id,
            tenant_id=tenant_id,
            role=role,
            context_code=req.context_code or "",
            context_mapping=req.context_mapping,
            patient_id=req.patient_id,
            document_ids=req.document_ids,
            include_web_info=req.include_web_info,
            conversation_history=history_turns,
            learning_mode=req.learning_mode,
        )

        final_answer = slm_result["answer"]
        final_grounding = slm_result["grounding"]
        final_status = slm_result["status_label"]
        suggested = slm_result["suggested"]
        refs = slm_result["refs"]
        web_sources = slm_result["web_sources"]
        analyzed_documents = slm_result["analyzed_documents"]
        token_usage = slm_result["token_usage"]

        async for chunk in stream_answer_chunks(final_answer):
            yield f"data: {json.dumps({'type': 'chunk', 'text': chunk})}\n\n"

        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        perf_monitor.record_ai((time.perf_counter() - start_time) * 1000.0)
        session_id, chat_log_id = _persist_chat_turn(
            req=req,
            user_id=user_id,
            current_user=current_user,
            answer=final_answer,
            grounding=final_grounding,
            status_label=final_status,
            elapsed_ms=elapsed_ms,
            suggested=suggested,
            token_usage=token_usage,
        )

        done_payload = {
            "type": "done",
            "answer": final_answer,
            "grounding_source": final_grounding,
            "retrieved_concepts_count": len(suggested),
            "suggested_codes": suggested[:4],
            "references": refs,
            "web_sources": web_sources,
            "analyzed_documents": analyzed_documents,
            "session_id": session_id,
            "chat_log_id": chat_log_id,
            "response_time_ms": elapsed_ms,
            "status": final_status,
            "navigation_actions": nav_actions,
            "token_usage": token_usage,
            "disclaimer": CLINICAL_DISCLAIMER,
        }
        yield f"data: {json.dumps(done_payload)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")
