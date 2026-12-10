"""
Patient & AI Assistant Document Reader (PDF + Image OCR + Database Terminology Scanner).

Supports:
- Native & scanned PDFs via PyMuPDF (`pymupdf`) with automatic RapidOCR fallback per page
- Clinical images (PNG, JPG, JPEG, WEBP, BMP, TIFF) via Pillow + RapidOCR ONNX Runtime
- AES-256-GCM encryption at rest for extracted clinical text via `crypto_vault`
- Automatic NAMASTE / WHO ICD-11 TM2 terminology detection against SQLite database
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import pymupdf
from PIL import Image, ImageOps

from backend.config import resolve_data_dir, settings
from backend.data.healthcare_db import get_db_connection
from backend.services.assistant_store import lookup_mapping_verification_status, sanitize_ai_text
from backend.services.crypto_vault import decrypt_field, encrypt_field
from backend.services.terminology_engine import terminology_engine

logger = logging.getLogger(__name__)

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
UPLOAD_DIR = os.path.join(resolve_data_dir(), "uploads")

ALLOWED_PDF_EXTS = {".pdf"}
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
ALLOWED_EXTENSIONS = ALLOWED_PDF_EXTS | ALLOWED_IMAGE_EXTS

CONTENT_TYPE_BY_EXT = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}

_OCR_LOCK = threading.Lock()
_OCR_ENGINE = None

_DOC_STOPWORDS = {
    "patient", "name", "age", "gender", "male", "female", "date", "visit", "doctor",
    "hospital", "clinic", "report", "clinical", "diagnosis", "notes", "summary",
    "prescription", "history", "normal", "result", "results", "value", "values",
    "range", "reference", "blood", "test", "laboratory", "page", "signed", "medical",
    "record", "abha", "address", "phone", "contact", "weight", "height", "pulse",
    "pressure", "temp", "temperature", "mg", "dl", "ml", "years", "year", "with",
    "from", "that", "this", "have", "been", "were", "also", "mild", "acute", "chronic",
    "right", "left", "bilateral", "tablet", "capsule", "syrup", "daily", "twice",
    "once", "after", "before", "food", "morning", "night", "days", "week", "weeks",
    "ayush", "ayushbridge", "fhir", "condition", "code", "namaste", "icd", "tm2",
}

_CODE_PATTERN = re.compile(r"\b(?:[A-Z]{1,4}-\d+(?:\.\d+)?|AYU-MOR-\d+|S[KMNOPQRST][0-9A-Z]{2}|[A-Z]{2})\b")


def ensure_patient_documents_table(con=None) -> None:
    """Create the patient_documents table idempotently if an older DB file lacks it."""
    own_con = con is None
    if own_con:
        con = get_db_connection()
    con.execute("""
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
        created_at TEXT NOT NULL
    );
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_patient_docs_patient ON patient_documents(patient_id);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_patient_docs_tenant ON patient_documents(tenant_id);")
    if own_con:
        con.commit()


def _get_ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    with _OCR_LOCK:
        if _OCR_ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR
            _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _run_ocr_on_image_bytes(image_bytes: bytes) -> str:
    """Run RapidOCR offline CPU text extraction on image bytes."""
    try:
        ocr = _get_ocr_engine()
        result, _ = ocr(image_bytes)
        if not result:
            return ""
        lines = [str(item[1]).strip() for item in result if isinstance(item, (list, tuple)) and len(item) >= 2 and item[1]]
        return "\n".join(line for line in lines if line)
    except Exception as exc:
        logger.warning("RapidOCR extraction failed: %s", exc)
        return ""


def validate_upload(filename: str, raw_bytes: bytes, content_type: str = "") -> Tuple[str, str]:
    """Validate extension, size, and magic bytes. Returns `(safe_filename, ext)`."""
    if not raw_bytes:
        raise ValueError("Uploaded file is empty.")
    max_bytes = max(1, settings.UPLOAD_MAX_MB) * 1024 * 1024
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"File exceeds maximum allowed size of {settings.UPLOAD_MAX_MB} MB.")

    base_name = os.path.basename((filename or "document").strip()) or "document"
    safe_name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", base_name)[:120]
    _, ext = os.path.splitext(safe_name)
    ext = ext.lower()

    if ext not in ALLOWED_EXTENSIONS:
        if "pdf" in (content_type or "").lower():
            ext = ".pdf"
            safe_name = f"{safe_name}.pdf"
        elif "png" in (content_type or "").lower():
            ext = ".png"
            safe_name = f"{safe_name}.png"
        elif "jpeg" in (content_type or "").lower() or "jpg" in (content_type or "").lower():
            ext = ".jpg"
            safe_name = f"{safe_name}.jpg"
        else:
            raise ValueError(
                "Unsupported file type. Upload a PDF (.pdf) or image (.png, .jpg, .jpeg, .webp, .bmp, .tiff)."
            )

    if ext == ".pdf":
        if not raw_bytes.lstrip()[:8].startswith(b"%PDF-"):
            raise ValueError("Invalid PDF file header.")
    elif ext == ".png":
        if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Invalid PNG image header.")
    elif ext in {".jpg", ".jpeg"}:
        if not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise ValueError("Invalid JPEG image header.")
    elif ext == ".webp":
        if not (raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"):
            raise ValueError("Invalid WEBP image header.")
    elif ext == ".bmp":
        if not raw_bytes.startswith(b"BM"):
            raise ValueError("Invalid BMP image header.")
    elif ext in {".tif", ".tiff"}:
        if not (raw_bytes.startswith(b"II*\x00") or raw_bytes.startswith(b"MM\x00*")):
            raise ValueError("Invalid TIFF image header.")

    return safe_name, ext


def extract_text_from_pdf_bytes(raw_bytes: bytes) -> Tuple[str, str, int]:
    """Extract embedded text from PDF pages, falling back to RapidOCR on scanned pages."""
    doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
    page_count = len(doc)
    max_text_pages = min(page_count, 30)
    ocr_pages_used = 0
    used_text = False
    used_ocr = False
    chunks: List[str] = []

    try:
        for idx in range(max_text_pages):
            page = doc[idx]
            page_text = (page.get_text("text") or "").strip()
            if len(page_text) >= 20:
                used_text = True
                chunks.append(f"[Page {idx + 1}]\n{page_text}")
            elif ocr_pages_used < 10:
                pix = page.get_pixmap(dpi=180)
                ocr_text = _run_ocr_on_image_bytes(pix.tobytes("png")).strip()
                ocr_pages_used += 1
                if ocr_text:
                    used_ocr = True
                    chunks.append(f"[Page {idx + 1} OCR]\n{ocr_text}")
    finally:
        doc.close()

    if used_text and used_ocr:
        method = "pymupdf_text+rapidocr"
    elif used_ocr:
        method = "pymupdf_rapidocr"
    else:
        method = "pymupdf_text"

    return "\n\n".join(chunks).strip(), method, page_count


def extract_text_from_image_bytes(raw_bytes: bytes) -> Tuple[str, str, int]:
    """Normalize image with Pillow and run RapidOCR to read clinical text."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        normalized = ImageOps.exif_transpose(img).convert("RGB")
        buf = io.BytesIO()
        normalized.save(buf, format="PNG")
        png_bytes = buf.getvalue()

    ocr_text = _run_ocr_on_image_bytes(png_bytes).strip()
    return ocr_text, "rapidocr_image", 1


def extract_document_text(raw_bytes: bytes, ext: str) -> Tuple[str, str, int]:
    """Dispatch PDF or image extraction and return `(text, extraction_method, page_count)`."""
    if ext == ".pdf":
        return extract_text_from_pdf_bytes(raw_bytes)
    return extract_text_from_image_bytes(raw_bytes)


def detect_clinical_codes_in_text(text: str, limit: int = 6) -> List[Dict[str, Any]]:
    """Scan extracted document text against the AYUSHBridge terminology database."""
    if not text or not text.strip():
        return []

    found: Dict[str, Dict[str, Any]] = {}

    def _add_match(match_obj) -> None:
        rec = match_obj.record
        code = rec.namaste_code
        score = round(float(getattr(match_obj, "score", 0.0)), 3)
        prev = found.get(code)
        if prev is not None and prev.get("similarity_score", 0.0) >= score:
            return
        bio_str = f"{rec.icd11_bio_code} ({rec.icd11_bio_display})" if rec.icd11_bio_code else "None"
        found[code] = {
            "system": rec.system_type,
            "namaste_code": rec.namaste_code,
            "namaste_display": rec.namaste_display,
            "native_script": rec.native_script,
            "tm2_code": rec.icd11_tm2_code,
            "tm2_display": rec.icd11_tm2_display,
            "biomedical": bio_str,
            "definition": getattr(rec, "ayush_definition", "") or "",
            "similarity_score": score,
            "confidence_tier": getattr(match_obj, "confidence_tier", "medium"),
            "match_strategy": f"document_scan:{getattr(match_obj, 'match_strategy', 'fts5')}",
            "equivalence": getattr(rec, "equivalence", "equivalent"),
            "verification_status": lookup_mapping_verification_status(rec.namaste_code),
        }

    # 1. Explicit code mentions (e.g. AAA-1, EC-3, A-2, SK01)
    for code_tok in _CODE_PATTERN.findall(text)[:12]:
        if len(code_tok) < 2:
            continue
        for m in terminology_engine.search(code_tok, limit=2, threshold=0.80):
            _add_match(m)

    # 2. Check significant clinical lines/segments & unique content words
    candidate_phrases: List[str] = []
    for raw_line in text.splitlines():
        clean_line = re.sub(r"[^A-Za-z0-9\-\s\u0900-\u097F\u0B80-\u0BFF\u0600-\u06FF]", " ", raw_line).strip()
        if not clean_line:
            continue
        words = [
            w for w in clean_line.split()
            if len(w) >= 4 and w.lower() not in _DOC_STOPWORDS and not w.isdigit()
        ]
        if not words:
            continue
        if 1 <= len(words) <= 4:
            candidate_phrases.append(" ".join(words))
        for w in words:
            if w not in candidate_phrases:
                candidate_phrases.append(w)
        if len(candidate_phrases) >= 24:
            break

    for phrase in candidate_phrases[:24]:
        for m in terminology_engine.search(phrase, limit=2, threshold=0.66):
            _add_match(m)

    ranked = sorted(found.values(), key=lambda x: x.get("similarity_score", 0.0), reverse=True)
    return ranked[:limit]


def save_and_process_document(
    *,
    filename: str,
    raw_bytes: bytes,
    content_type: str,
    tenant_id: str,
    user_id: str,
    patient_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate, save to disk, extract PDF/OCR text, scan DB codes, and persist metadata."""
    safe_name, ext = validate_upload(filename, raw_bytes, content_type=content_type)
    resolved_ct = CONTENT_TYPE_BY_EXT.get(ext, content_type or "application/octet-stream")

    doc_id = f"doc-{uuid.uuid4().hex[:10]}"
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    rel_storage = os.path.join("data", "uploads", f"{doc_id}{ext}")
    abs_storage = os.path.join(_PROJECT_ROOT, rel_storage)

    with open(abs_storage, "wb") as fh:
        fh.write(raw_bytes)

    extracted_text, extraction_method, page_count = extract_document_text(raw_bytes, ext)
    detected_codes = detect_clinical_codes_in_text(extracted_text, limit=6)

    preview_source = sanitize_ai_text(extracted_text) if extracted_text else ""
    preview = preview_source[:360] + ("..." if len(preview_source) > 360 else "")
    enc_text = encrypt_field(extracted_text) if extracted_text else ""
    now_iso = datetime.now(timezone.utc).isoformat()

    con = get_db_connection()
    ensure_patient_documents_table(con)
    con.execute("""
        INSERT INTO patient_documents (
            id, tenant_id, patient_id, uploaded_by, filename, content_type, file_ext,
            file_size, storage_path, extraction_method, page_count, extracted_text_enc,
            extracted_preview, detected_codes_json, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        doc_id,
        tenant_id or "ten-community",
        patient_id,
        user_id or "usr-001",
        safe_name,
        resolved_ct,
        ext,
        len(raw_bytes),
        rel_storage,
        extraction_method,
        page_count,
        enc_text,
        preview,
        json.dumps(detected_codes),
        now_iso,
    ))
    con.commit()

    return {
        "id": doc_id,
        "patient_id": patient_id,
        "filename": safe_name,
        "content_type": resolved_ct,
        "file_ext": ext,
        "file_size": len(raw_bytes),
        "extraction_method": extraction_method,
        "page_count": page_count,
        "extracted_text": extracted_text,
        "extracted_preview": preview,
        "detected_codes": detected_codes,
        "created_at": now_iso,
    }


def _row_to_doc_dict(row: Tuple[Any, ...], include_text: bool = False) -> Dict[str, Any]:
    try:
        detected = json.loads(row[13]) if row[13] else []
    except Exception:
        detected = []
    item = {
        "id": row[0],
        "tenant_id": row[1],
        "patient_id": row[2],
        "uploaded_by": row[3],
        "filename": row[4],
        "content_type": row[5],
        "file_ext": row[6],
        "file_size": row[7],
        "storage_path": row[8],
        "extraction_method": row[9],
        "page_count": row[10],
        "extracted_preview": row[12] or "",
        "detected_codes": detected,
        "created_at": row[14],
    }
    if include_text:
        item["extracted_text"] = decrypt_field(row[11]) if row[11] else ""
    return item


def list_documents(
    *,
    tenant_id: str,
    role: str,
    patient_id: Optional[str] = None,
    user_id: Optional[str] = None,
    limit: int = 30,
) -> List[Dict[str, Any]]:
    """List uploaded documents respecting tenant isolation."""
    con = get_db_connection()
    ensure_patient_documents_table(con)
    cols = (
        "id, tenant_id, patient_id, uploaded_by, filename, content_type, file_ext, "
        "file_size, storage_path, extraction_method, page_count, extracted_text_enc, "
        "extracted_preview, detected_codes_json, created_at"
    )
    if patient_id:
        if role == "admin":
            rows = con.execute(
                f"SELECT {cols} FROM patient_documents WHERE patient_id = ? ORDER BY created_at DESC LIMIT ?",
                (patient_id, limit),
            ).fetchall()
        else:
            rows = con.execute(
                f"SELECT {cols} FROM patient_documents WHERE patient_id = ? AND tenant_id = ? ORDER BY created_at DESC LIMIT ?",
                (patient_id, tenant_id, limit),
            ).fetchall()
    elif role == "admin":
        rows = con.execute(
            f"SELECT {cols} FROM patient_documents ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    else:
        rows = con.execute(
            f"SELECT {cols} FROM patient_documents WHERE tenant_id = ? OR uploaded_by = ? ORDER BY created_at DESC LIMIT ?",
            (tenant_id, user_id or "", limit),
        ).fetchall()
    return [_row_to_doc_dict(r, include_text=False) for r in rows]


def get_document_by_id(
    doc_id: str,
    *,
    tenant_id: str,
    role: str,
    user_id: Optional[str] = None,
    include_text: bool = True,
) -> Optional[Dict[str, Any]]:
    """Fetch a single uploaded document with tenant access checks."""
    con = get_db_connection()
    ensure_patient_documents_table(con)
    row = con.execute("""
        SELECT id, tenant_id, patient_id, uploaded_by, filename, content_type, file_ext,
               file_size, storage_path, extraction_method, page_count, extracted_text_enc,
               extracted_preview, detected_codes_json, created_at
        FROM patient_documents WHERE id = ?
    """, (doc_id,)).fetchone()
    if not row:
        return None
    if role != "admin" and row[1] != tenant_id and row[3] != user_id:
        raise PermissionError("Access denied. Document belongs to another clinical tenant.")
    return _row_to_doc_dict(row, include_text=include_text)


def delete_document_by_id(
    doc_id: str,
    *,
    tenant_id: str,
    role: str,
    user_id: Optional[str] = None,
    patient_id: Optional[str] = None,
) -> bool:
    """Delete an uploaded document record and its binary file safely."""
    doc = get_document_by_id(doc_id, tenant_id=tenant_id, role=role, user_id=user_id, include_text=False)
    if not doc:
        return False
    if patient_id and doc.get("patient_id") != patient_id:
        return False

    con = get_db_connection()
    con.execute("DELETE FROM patient_documents WHERE id = ?", (doc_id,))
    con.commit()

    abs_path = os.path.join(_PROJECT_ROOT, doc["storage_path"])
    if os.path.isfile(abs_path):
        try:
            os.remove(abs_path)
        except OSError:
            pass
    return True


def get_documents_for_ai_context(
    *,
    tenant_id: str,
    role: str,
    user_id: str,
    patient_id: Optional[str] = None,
    document_ids: Optional[List[str]] = None,
    max_docs: int = 5,
) -> List[Dict[str, Any]]:
    """Load decrypted extracted text & detected DB codes for AI Assistant grounding."""
    collected: Dict[str, Dict[str, Any]] = {}

    for doc_id in (document_ids or [])[:max_docs]:
        try:
            d = get_document_by_id(doc_id, tenant_id=tenant_id, role=role, user_id=user_id, include_text=True)
            if d:
                collected[d["id"]] = d
        except PermissionError:
            continue

    if patient_id:
        con = get_db_connection()
        ensure_patient_documents_table(con)
        if role == "admin":
            rows = con.execute("""
                SELECT id, tenant_id, patient_id, uploaded_by, filename, content_type, file_ext,
                       file_size, storage_path, extraction_method, page_count, extracted_text_enc,
                       extracted_preview, detected_codes_json, created_at
                FROM patient_documents WHERE patient_id = ?
                ORDER BY created_at DESC LIMIT ?
            """, (patient_id, max_docs)).fetchall()
        else:
            rows = con.execute("""
                SELECT id, tenant_id, patient_id, uploaded_by, filename, content_type, file_ext,
                       file_size, storage_path, extraction_method, page_count, extracted_text_enc,
                       extracted_preview, detected_codes_json, created_at
                FROM patient_documents WHERE patient_id = ? AND tenant_id = ?
                ORDER BY created_at DESC LIMIT ?
            """, (patient_id, tenant_id, max_docs)).fetchall()
        for r in rows:
            d = _row_to_doc_dict(r, include_text=True)
            collected.setdefault(d["id"], d)

    return list(collected.values())[:max_docs]
