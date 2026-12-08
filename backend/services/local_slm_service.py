"""
AYUSHBridge Local Small Language Model (SLM) Engine (`ayushbridge-db-slm-v1`).

Replaces external Gemini API calls with a self-contained Local SLM pipeline:
1. Database-Trained Semantic & Lexical Index:
   - Compiles character n-gram & word TF-IDF embeddings directly from SQLite
     (`ayush_codes`, `icd11_tm_concepts`, `concept_mappings`, `mapping_verifications`)
     so clinical lookup & crosswalk ranking stay 100% grounded in the database.
2. Patient & Uploaded Document Reader Integration:
   - Reads extracted text & OCR findings from patient PDFs and images stored in
     `patient_documents`, plus patient EHR consultations, surfacing clinical findings
     and matching verified NAMASTE & WHO ICD-11 TM2 codes.
3. Supplemental Internet Reference Enrichment:
   - Incorporates sanitized web reference snippets (Wikipedia / Europe PMC) in a
     clearly separated section without ever fabricating clinical codes.
4. Optional Local Generative Runtime (Ollama):
   - When `LOCAL_SLM_PROVIDER` is `"ollama"` (or `"auto"` with a live local Ollama
     server on `LOCAL_SLM_BASE_URL`), refines prose strictly from the retrieved
     database records, uploaded PDF/image extracts, and web snippets.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import threading
from collections import Counter
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx
import numpy as np

from backend.config import settings
from backend.data.healthcare_db import DB_PATH, get_db_connection
from backend.services.assistant_store import lookup_mapping_verification_status, sanitize_ai_text
from backend.services.crypto_vault import decrypt_field
from backend.services.terminology_engine import terminology_engine, transliteration_key

logger = logging.getLogger(__name__)

_CLINICAL_STOPWORDS = {
    "what", "which", "where", "when", "why", "how", "who", "whom", "is", "are", "was", "were",
    "do", "does", "did", "can", "could", "would", "should", "will", "the", "a", "an", "and", "or",
    "in", "on", "at", "to", "for", "of", "from", "by", "with", "about", "as", "into", "between",
    "difference", "differences", "explain", "tell", "me", "us", "you", "your", "my", "our", "find",
    "show", "give", "help", "please", "define", "meaning", "code", "codes", "tm2", "tm1", "icd",
    "icd11", "icd-11", "namaste", "fhir", "r4", "ayurveda", "siddha", "unani", "ayush", "ayushbridge",
    "map", "mapped", "mapping", "mappings", "dual", "coded", "dual-coded", "dual-coding", "crosswalk",
    "terminology", "terminologies", "concept", "concepts", "system", "systems", "disorder", "disorders",
    "hello", "hi", "hey", "thanks", "thank", "good", "morning", "evening", "afternoon",
    "represents", "represent", "representing", "condition", "conditions", "clinical", "work", "works",
    "working", "use", "using", "used", "result", "results", "corresponding", "module", "portal",
    "feature", "features", "architecture", "platform", "tool", "tools", "structure", "resource",
    "resources", "record", "records", "medical", "medicine", "traditional", "standard", "standards",
    "abdm", "nrces", "hl7", "mms", "chapter", "26", "guideline", "guidelines", "previous", "saved",
    "search", "searching", "history", "overview", "dashboard", "patient", "patients", "abha",
    "disease", "diseases", "term", "terms", "name", "names", "example", "examples", "list",
    "troubleshoot", "issue", "issues", "understand", "type", "types", "compare", "comparison",
    "see", "view", "open", "get", "know", "need", "want", "looking", "look",
    "read", "summarize", "summary", "analyze", "report", "reports", "pdf", "pdfs", "image", "images",
    "uploaded", "upload", "file", "files", "document", "documents", "attach", "attached", "this", "that",
    "internet", "web", "more", "information", "details", "detail", "say", "says", "written", "mention", "mentioned",
}

_PLATFORM_OR_STANDARDS_TOPICS = (
    "what is fhir", "fhir condition", "explain fhir", "fhir r4", "abdm dual", "nrces",
    "dual coding standard", "dual-coding profile", "what is tm2", "what is icd-11", "what is icd 11",
    "chapter 26", "who icd-11", "icd 11 tm2", "icd-11 tm2", "explain namaste", "how to use",
    "purpose of ayushbridge", "previous mapping", "where can i", "guide me", "show me how",
    "terminology mapping work", "how does terminology", "explain my mapping", "find a terminology",
    "corresponding namaste", "difference between namaste", "troubleshoot", "greeting",
)


def _is_greeting_only(msg: str) -> bool:
    tokens = re.findall(r"[a-z]+", (msg or "").lower())
    return bool(tokens) and len(tokens) <= 4 and all(
        t in {"hi", "hello", "hey", "namaste", "thanks", "thank", "you", "good", "morning", "afternoon", "evening"}
        for t in tokens
    )


def _extract_clinical_query(raw_query: str) -> str:
    """Strip conversational phrasing so database SLM & FTS5 match clinical concepts accurately."""
    tokens = re.findall(r"[A-Za-z0-9\-\u00C0-\u024F\u0900-\u097F\u0B80-\u0BFF\u0600-\u06FF]+", raw_query)
    kept = [t for t in tokens if t.lower() not in _CLINICAL_STOPWORDS and len(t) > 1]
    return " ".join(kept).strip()


def _estimate_token_usage(prompt_text: str, answer_text: str) -> Dict[str, int]:
    p_toks = max(1, int(len((prompt_text or "").split()) * 1.35))
    c_toks = max(1, int(len((answer_text or "").split()) * 1.35))
    return {
        "prompt_tokens": p_toks,
        "candidates_tokens": c_toks,
        "total_tokens": p_toks + c_toks,
    }


def _hashed_ngrams(text: str, dim: int = 512) -> np.ndarray:
    """Build an L2-normalized character 3/4-gram + word semantic feature vector."""
    vec = np.zeros(dim, dtype=np.float32)
    norm = re.sub(r"\s+", " ", (text or "").lower()).strip()
    if not norm:
        return vec
    padded = f" {norm} "
    counts: Counter = Counter()
    for n in (3, 4):
        for i in range(max(0, len(padded) - n + 1)):
            counts[padded[i:i + n]] += 1.0
    for w in re.findall(r"[a-z0-9\-\u0900-\u097F\u0B80-\u0BFF\u0600-\u06FF]+", norm):
        if len(w) >= 3:
            counts[f"w:{w}"] += 2.5
    for tok, wt in counts.items():
        idx = hash(tok) % dim
        vec[idx] += math.sqrt(wt)
    mag = float(np.linalg.norm(vec))
    if mag > 1e-8:
        vec /= mag
    return vec


class DatabaseSLMIndex:
    """
    In-process Small Language Model semantic index trained directly on the local
    AYUSHBridge SQLite terminology & mapping tables (`data/ayushbridge.db`).
    """

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim
        self._lock = threading.Lock()
        self._built_for_db: Optional[str] = None
        self._matrix: Optional[np.ndarray] = None
        self._items: List[Dict[str, Any]] = []

    def _ensure_built(self) -> None:
        if self._matrix is not None and self._built_for_db == DB_PATH:
            return
        with self._lock:
            if self._matrix is not None and self._built_for_db == DB_PATH:
                return
            items: List[Dict[str, Any]] = []
            vecs: List[np.ndarray] = []

            con = sqlite3.connect(DB_PATH)
            try:
                rows = con.execute("""
                    SELECT m.source_system, m.source_code, m.source_display,
                           COALESCE(a.native_script, ''), COALESCE(a.short_definition, a.long_definition, a.english_name, ''),
                           m.target_code, m.target_display,
                           COALESCE(m.biomedical_code, ''), COALESCE(m.biomedical_display, ''),
                           COALESCE(m.equivalence, 'equivalent'),
                           COALESCE(a.english_name, '')
                    FROM concept_mappings m
                    LEFT JOIN ayush_codes a ON a.code = m.source_code
                """).fetchall()
                for r in rows:
                    doc_text = " ".join(
                        p for p in [
                            r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[10],
                            transliteration_key(r[2] or ""),
                            transliteration_key(r[10] or ""),
                        ] if p
                    )
                    items.append({
                        "system": (r[0] or "Ayurveda").capitalize(),
                        "namaste_code": r[1],
                        "namaste_display": r[2],
                        "native_script": r[3],
                        "definition": r[4],
                        "tm2_code": r[5],
                        "tm2_display": r[6],
                        "biomedical_code": r[7],
                        "biomedical_display": r[8],
                        "equivalence": r[9],
                    })
                    vecs.append(_hashed_ngrams(doc_text, self.dim))
            finally:
                con.close()

            self._items = items
            self._matrix = np.vstack(vecs) if vecs else np.zeros((0, self.dim), dtype=np.float32)
            self._built_for_db = DB_PATH

    def semantic_search(self, query: str, limit: int = 5, min_sim: float = 0.34) -> List[Dict[str, Any]]:
        self._ensure_built()
        if self._matrix is None or self._matrix.shape[0] == 0 or not query.strip():
            return []
        q_vec = _hashed_ngrams(f"{query} {transliteration_key(query)}", self.dim)
        scores = self._matrix @ q_vec
        top_k = min(limit * 2, len(self._items))
        top_idx = np.argpartition(scores, -top_k)[-top_k:]
        ranked = sorted(top_idx, key=lambda i: float(scores[i]), reverse=True)

        results: List[Dict[str, Any]] = []
        seen = set()
        for idx in ranked:
            sim = float(scores[idx])
            if sim < min_sim:
                continue
            item = dict(self._items[int(idx)])
            if item["namaste_code"] in seen:
                continue
            seen.add(item["namaste_code"])
            bio_str = (
                f"{item['biomedical_code']} ({item['biomedical_display']})"
                if item["biomedical_code"]
                else "None"
            )
            item["biomedical"] = bio_str
            item["similarity_score"] = round(min(0.99, sim), 3)
            item["confidence_tier"] = "high" if sim >= 0.60 else "medium"
            item["match_strategy"] = "local_slm_semantic"
            item["provenance"] = "AYUSHBridge-LocalSLM-SQLite"
            item["verification_status"] = lookup_mapping_verification_status(item["namaste_code"])
            results.append(item)
            if len(results) >= limit:
                break
        return results


database_slm_index = DatabaseSLMIndex()


def _search_database_directly(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Query local SQLite database directly across ayush_codes and concept_mappings."""
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    clean_q = query.strip()
    search_term = f"%{clean_q}%"
    q_tkey = transliteration_key(clean_q)

    rows = cur.execute("""
        SELECT a.system, a.code, a.term, a.native_script, COALESCE(a.short_definition, a.long_definition, a.english_name, ''),
               m.target_code, m.target_display, m.biomedical_code, m.biomedical_display, m.equivalence, a.english_name
        FROM ayush_codes a
        LEFT JOIN concept_mappings m ON a.code = m.source_code
        WHERE a.code LIKE ?
           OR a.term LIKE ?
           OR a.native_script LIKE ?
           OR a.english_name LIKE ?
        LIMIT ?
    """, (search_term, search_term, search_term, search_term, limit * 2)).fetchall()

    if not rows and q_tkey and len(q_tkey) >= 4:
        cand_rows = cur.execute("""
            SELECT a.system, a.code, a.term, a.native_script, COALESCE(a.short_definition, a.long_definition, a.english_name, ''),
                   m.target_code, m.target_display, m.biomedical_code, m.biomedical_display, m.equivalence, a.english_name
            FROM ayush_codes a
            LEFT JOIN concept_mappings m ON a.code = m.source_code
            WHERE m.target_code IS NOT NULL
        """).fetchall()
        matched_rows = []
        for r in cand_rows:
            term_tkey = transliteration_key(r[2] or "")
            eng_tkey = transliteration_key(r[10] or "")
            if q_tkey == term_tkey or (len(q_tkey) >= 4 and (q_tkey in term_tkey or q_tkey in eng_tkey)):
                matched_rows.append(r)
                if len(matched_rows) >= limit:
                    break
        rows = matched_rows

    con.close()

    results = []
    seen_codes = set()
    for r in rows:
        code = r[1]
        if code in seen_codes:
            continue
        seen_codes.add(code)
        tm2_code = r[5] or "Pending Review"
        tm2_display = r[6] or (r[10] or "No direct TM2 counterpart mapped")
        results.append({
            "system": (r[0] or "Ayurveda").capitalize() if r[0] else "Ayurveda",
            "namaste_code": code,
            "namaste_display": r[2],
            "native_script": r[3] or "",
            "definition": r[4] or "",
            "tm2_code": tm2_code,
            "tm2_display": tm2_display,
            "biomedical_code": r[7] or "",
            "biomedical_display": r[8] or "",
            "equivalence": r[9] or "related",
            "similarity_score": 0.90 if q_tkey and transliteration_key(r[2] or "") == q_tkey else 0.78,
        })
        if len(results) >= limit:
            break
    return results


def _load_patient_ehr_context(patient_id: str, tenant_id: str, role: str) -> Optional[Dict[str, Any]]:
    """Load patient demographics and dual-coded consultations for Local SLM context."""
    if not patient_id:
        return None
    con = get_db_connection()
    p_row = con.execute("""
        SELECT id, abha_id, name, age, gender, blood_group, tenant_id
        FROM patients WHERE id = ?
    """, (patient_id,)).fetchone()
    if not p_row:
        return None
    if role != "admin" and p_row[6] and p_row[6] != tenant_id:
        return None

    c_rows = con.execute("""
        SELECT visit_date, diagnosis_text, namaste_code, namaste_display,
               icd11_tm2_code, icd11_tm2_display, icd11_bio_code, icd11_bio_display, notes
        FROM consultations WHERE patient_id = ?
        ORDER BY visit_date DESC LIMIT 5
    """, (patient_id,)).fetchall()

    consultations = []
    for r in c_rows:
        consultations.append({
            "visit_date": r[0],
            "diagnosis_text": r[1],
            "namaste_code": r[2],
            "namaste_display": r[3],
            "tm2_code": r[4],
            "tm2_display": r[5],
            "biomedical_code": r[6] or "",
            "biomedical_display": r[7] or "",
            "notes": decrypt_field(r[8]) if r[8] else "",
        })

    return {
        "id": p_row[0],
        "abha_id": decrypt_field(p_row[1]),
        "name": p_row[2],
        "age": p_row[3],
        "gender": p_row[4],
        "blood_group": p_row[5] or "",
        "consultations": consultations,
    }


def _extract_relevant_doc_highlights(doc_text: str, question: str, max_lines: int = 8) -> List[str]:
    """Select the most question-relevant clinical lines from an uploaded PDF or image OCR text."""
    if not doc_text:
        return []
    raw_lines = [ln.strip() for ln in doc_text.splitlines() if ln.strip() and not ln.strip().startswith("[Page ")]
    if not raw_lines:
        return []

    q_words = {
        w.lower() for w in re.findall(r"[A-Za-z0-9\-\u0900-\u097F\u0B80-\u0BFF\u0600-\u06FF]+", question or "")
        if len(w) >= 3 and w.lower() not in _CLINICAL_STOPWORDS
    }
    clinical_cues = ("diagnosis", "impression", "finding", "complaint", "chief", "hb", "glucose", "bp", "sugar", "pain", "fever", "migraine", "ayurveda", "siddha", "unani", "rx", "plan", "note", "code")

    scored: List[Tuple[int, int, str]] = []
    for idx, line in enumerate(raw_lines[:80]):
        low = line.lower()
        score = 0
        for qw in q_words:
            if qw in low:
                score += 4
        for cue in clinical_cues:
            if cue in low:
                score += 1
        if re.search(r"\d", line):
            score += 1
        scored.append((score, -idx, line))

    scored.sort(reverse=True)
    chosen = [ln for sc, _, ln in scored[:max_lines]]
    return chosen


def retrieve_grounded_concepts(
    *,
    raw_query: str,
    context_code: str = "",
    context_mapping: Optional[Dict[str, Any]] = None,
    uploaded_docs: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], bool, Optional[Dict[str, Any]]]:
    """
    Retrieve database-grounded NAMASTE + ICD-11 TM2 concepts from SQLite & uploaded PDFs/images.
    Returns `(suggested_concepts, is_standards_or_guide, enriched_mapping)`.
    """
    msg = raw_query.lower()
    suggested: List[Dict[str, Any]] = []

    enriched_mapping: Optional[Dict[str, Any]] = None
    if context_mapping and isinstance(context_mapping, dict):
        enriched_mapping = dict(context_mapping)
        src_code = str(enriched_mapping.get("source_code") or context_code or "").strip()
        if src_code and not enriched_mapping.get("verification_status"):
            enriched_mapping["verification_status"] = lookup_mapping_verification_status(src_code)

    clinical_phrase = _extract_clinical_query(raw_query)
    is_standards_or_guide = (not clinical_phrase) and (not uploaded_docs) and (
        any(topic in msg for topic in _PLATFORM_OR_STANDARDS_TOPICS) or _is_greeting_only(msg)
    )

    if not is_standards_or_guide and not enriched_mapping:
        candidates_seen: Dict[str, Any] = {}
        search_queries: List[Tuple[str, float]] = []
        if context_code and context_code.strip():
            search_queries.append((context_code.strip(), 0.35))
        if clinical_phrase:
            search_queries.append((clinical_phrase, 0.52))
            for tok in clinical_phrase.split():
                if len(tok) >= 4 and tok.lower() not in _CLINICAL_STOPWORDS:
                    search_queries.append((tok, 0.58))

        for sq, thresh in search_queries:
            for m in terminology_engine.search(sq, limit=5, threshold=thresh):
                code = m.record.namaste_code
                prev = candidates_seen.get(code)
                if prev is None or getattr(m, "score", 0.0) > getattr(prev, "score", 0.0):
                    candidates_seen[code] = m

        engine_matches = sorted(candidates_seen.values(), key=lambda m: getattr(m, "score", 0.0), reverse=True)[:5]
        for m in engine_matches:
            rec = m.record
            bio_str = f"{rec.icd11_bio_code} ({rec.icd11_bio_display})" if rec.icd11_bio_code else "None"
            suggested.append({
                "system": rec.system_type,
                "namaste_code": rec.namaste_code,
                "namaste_display": rec.namaste_display,
                "native_script": rec.native_script,
                "tm2_code": rec.icd11_tm2_code,
                "tm2_display": rec.icd11_tm2_display,
                "biomedical": bio_str,
                "definition": getattr(rec, "ayush_definition", "") or getattr(rec, "definition", ""),
                "similarity_score": round(getattr(m, "score", 1.0), 3),
                "confidence_tier": getattr(m, "confidence_tier", "high"),
                "match_strategy": getattr(m, "match_strategy", "hybrid_fts5"),
                "explanation": getattr(m, "explanation", ""),
                "provenance": getattr(rec, "provenance", "AYUSH-WHO-Crosswalk"),
                "equivalence": getattr(rec, "equivalence", "equivalent"),
                "verification_status": lookup_mapping_verification_status(rec.namaste_code),
            })

        # Direct SQLite transliteration/LIKE lookup
        if len(suggested) < 3 and clinical_phrase:
            words = [w for w in re.findall(r"\w+", clinical_phrase) if len(w) > 3 and w.lower() not in _CLINICAL_STOPWORDS]
            for w in words[:3]:
                for r in _search_database_directly(w, limit=3):
                    if not any(s["namaste_code"] == r["namaste_code"] for s in suggested):
                        bio_str = f"{r['biomedical_code']} ({r['biomedical_display']})" if r["biomedical_code"] else "None"
                        suggested.append({
                            "system": r["system"],
                            "namaste_code": r["namaste_code"],
                            "namaste_display": r["namaste_display"],
                            "native_script": r["native_script"],
                            "tm2_code": r["tm2_code"],
                            "tm2_display": r["tm2_display"],
                            "biomedical": bio_str,
                            "definition": r["definition"],
                            "similarity_score": r.get("similarity_score", 0.78),
                            "match_strategy": "sqlite_transliteration",
                            "verification_status": lookup_mapping_verification_status(r["namaste_code"]),
                        })

        # Local Database-Trained SLM Semantic Vector Index fallback when lexical search found < 2 items
        if len(suggested) < 2 and clinical_phrase and len(clinical_phrase) >= 4:
            for item in database_slm_index.semantic_search(clinical_phrase, limit=3, min_sim=0.38):
                if not any(s["namaste_code"] == item["namaste_code"] for s in suggested):
                    suggested.append(item)

        # Merge concepts detected inside uploaded patient PDFs / images
        for doc in (uploaded_docs or []):
            for dc in (doc.get("detected_codes") or []):
                if not any(s["namaste_code"] == dc.get("namaste_code") for s in suggested):
                    suggested.append(dc)

    return suggested[:6], is_standards_or_guide, enriched_mapping


def _compose_database_slm_answer(
    *,
    raw_query: str,
    suggested: List[Dict[str, Any]],
    enriched_mapping: Optional[Dict[str, Any]],
    patient_ctx: Optional[Dict[str, Any]],
    uploaded_docs: List[Dict[str, Any]],
    web_sources: List[Dict[str, str]],
    conversation_history: List[Dict[str, str]],
    learning_mode: bool,
) -> Tuple[str, str, str]:
    """Synthesize a structured answer strictly from DB records, uploaded PDFs/images, and web context."""
    msg = raw_query.lower()
    status_label = "success"
    grounding_parts = [f"Local SLM ({settings.LOCAL_SLM_MODEL}) + SQLite DB"]

    sections: List[str] = []

    if learning_mode:
        sections.append(
            "> **Learning Mode Active:** Breaking down terminology alignments, FHIR R4 bindings, and clinical context step-by-step."
        )

    # 1. Patient & Uploaded PDF/Image Findings
    if patient_ctx or uploaded_docs:
        doc_lines: List[str] = ["### Patient Clinical Records & Uploaded Document Analysis"]
        if patient_ctx:
            doc_lines.append(
                f"- **Patient:** {patient_ctx['name']} ({patient_ctx['age']} yrs, {patient_ctx['gender']}, "
                f"ABHA: `{patient_ctx['abha_id']}`)"
            )
            if patient_ctx.get("consultations"):
                latest = patient_ctx["consultations"][0]
                doc_lines.append(
                    f"- **Latest Recorded Consultation ({latest['visit_date']}):** "
                    f"`{latest['namaste_code']}` {latest['namaste_display']} -> TM2 `{latest['tm2_code']}`"
                )
        for d in uploaded_docs:
            method_label = {
                "pymupdf_text": "PDF Text Reader",
                "pymupdf_rapidocr": "Scanned PDF OCR",
                "pymupdf_text+rapidocr": "PDF Text + OCR",
                "rapidocr_image": "Image OCR",
            }.get(d.get("extraction_method", ""), d.get("extraction_method", "Document Reader"))
            doc_lines.append(
                f"- **Uploaded File:** `{d.get('filename')}` ({method_label}, {d.get('page_count', 1)} page(s))"
            )
            extracted = (d.get("extracted_text") or "").strip()
            highlights = _extract_relevant_doc_highlights(extracted, raw_query, max_lines=6)
            if highlights:
                doc_lines.append("  - **Extracted Findings from File:**")
                for h in highlights:
                    doc_lines.append(f"    - {h[:260]}")
            else:
                doc_lines.append("  - *No readable text lines were detected in this image/PDF.*")
        sections.append("\n".join(doc_lines))
        grounding_parts.append(f"{len(uploaded_docs)} Uploaded Doc(s)")

    # 2. Core Database Grounded Answer
    if enriched_mapping:
        src_disp = enriched_mapping.get("source_display", "N/A")
        src_code = enriched_mapping.get("source_code", "N/A")
        tgt_disp = enriched_mapping.get("target_display", "N/A")
        tgt_code = enriched_mapping.get("target_code", "N/A")
        rel = enriched_mapping.get("equivalence", "related")
        conf = enriched_mapping.get("confidence_display", "Calculated by engine")
        ver_status = enriched_mapping.get("verification_status", "unverified")
        bio = enriched_mapping.get("biomedical", "None")
        sections.append(
            f"### Mapping Explanation: {src_disp} (`{src_code}`)\n\n"
            f"| Field | Value |\n| :--- | :--- |\n"
            f"| **Source Terminology** | {src_disp} (`{src_code}` — {enriched_mapping.get('system_type', 'AYUSH')}) |\n"
            f"| **Target ICD-11 TM2** | {tgt_disp} (`{tgt_code}`) |\n"
            f"| **Biomedical MMS** | {bio} |\n"
            f"| **Mapping Relationship** | `{rel}` |\n"
            f"| **Calculated Confidence** | {conf} |\n"
            f"| **Verification Status** | **{ver_status}** |\n\n"
            "Note: Engine-generated confidence scores indicate database lexical/semantic similarity and require expert clinical review before marking a crosswalk as approved."
        )
        grounding_parts.append(f"Mapping Inspector ({ver_status})")

    elif suggested:
        top = suggested[0]
        script_clause = f" (Native Script: {top['native_script']})" if top.get("native_script") else ""
        def_clause = (
            f"\n\n**Official Database Clinical Definition:**\n_{top['definition']}_"
            if top.get("definition")
            else ""
        )
        alt_block = ""
        if len(suggested) > 1:
            alt_lines = [
                f"- **{s['namaste_display']}** (`{s['namaste_code']}` / {s['system']}) -> TM2: `{s['tm2_code']}` ({s['tm2_display']})"
                for s in suggested[1:4]
            ]
            alt_block = "\n\n**Related Registered Alignments in Database:**\n" + "\n".join(alt_lines)

        dual_block = ""
        if any(w in msg for w in ("dual code", "dual-code", "how is", "coding", "mapping", "fhir")) or uploaded_docs:
            dual_block = (
                f"\n\n**Dual-Coding Alignment (ABDM / NRCES):**\n"
                f"Under ABDM guidelines, `{top['namaste_display']}` binds NAMASTE code `{top['namaste_code']}` "
                f"to WHO ICD-11 TM2 `{top['tm2_code']}` ({top['tm2_display']}). "
                f"Verification status: **{top.get('verification_status', 'unverified')}**."
            )

        sections.append(
            f"Based on local SLM retrieval strictly grounded in the AYUSHBridge SQLite database, "
            f"the primary terminology alignment is **{top['namaste_display']}**{script_clause}.\n\n"
            f"- **Traditional System:** {top['system']}\n"
            f"- **Official NAMASTE Code:** `{top['namaste_code']}`\n"
            f"- **WHO ICD-11 TM2 Classification:** `{top['tm2_code']}` ({top['tm2_display']})\n"
            f"- **Biomedical MMS Equivalent:** {top.get('biomedical', 'None')}\n"
            f"- **Verification Status:** {top.get('verification_status', 'unverified')}"
            f"{def_clause}{dual_block}{alt_block}"
        )
        grounding_parts.append(f"Match {top.get('similarity_score', 1.0) * 100:.1f}%")

    elif any(topic in msg for topic in ("what is fhir", "fhir condition", "explain fhir", "fhir r4", "abdm dual", "dual coding standard", "dual-coding profile", "nrces")):
        sections.append(
            "### HL7 FHIR R4 Dual-Coding in AYUSHBridge (ABDM / NRCES)\n\n"
            "Under Ayushman Bharat Digital Mission (ABDM) and NRCES guidelines, an AYUSH diagnosis is encoded inside a single HL7 FHIR R4 `Condition` resource with parallel `Condition.code.coding` entries:\n\n"
            f"1. **Primary NAMASTE Coding (`{settings.NAMASTE_SYSTEM_URI}`):** Preserves the exact Ayurveda, Siddha, or Unani morbidity code and native script.\n"
            f"2. **Secondary WHO ICD-11 TM2 Coding (`{settings.ICD11_TM2_SYSTEM_URI}`):** Provides international Chapter 26 TM2 standardization.\n"
            "3. **Tertiary Biomedical Crosswalk (`http://id.who.int/icd/release/11/mms`):** Connects traditional patterns to modern biomedical ICD-11 codes.\n\n"
            "Open **FHIR R4 Generator** in the sidebar to inspect or export validated NRCES JSON bundles."
        )

    elif any(topic in msg for topic in ("what is tm2", "chapter 26", "who icd-11", "icd 11 tm2", "icd-11 tm2", "explain namaste", "difference between namaste")):
        sections.append(
            "### NAMASTE vs. WHO ICD-11 Chapter 26 (TM2)\n\n"
            "- **NAMASTE (Ministry of AYUSH):** India's standardized morbidity classification with **7,358 official codes** across **Ayurveda**, **Siddha**, and **Unani**.\n"
            "- **WHO ICD-11 Chapter 26 — Module 2 (TM2):** Global traditional medicine classification (**1,120 concepts** in AYUSHBridge) aligned with NAMASTE.\n"
            "- **Dual Coding Benefit:** Clinicians preserve authentic AYUSH diagnoses alongside global statistical and insurance interoperability."
        )

    elif _is_greeting_only(msg):
        sections.append(
            "Hello! I am your **AYUSHBridge Local SLM Clinical Assistant**, running on your local database with PDF/image OCR support and optional internet reference lookup.\n\n"
            "You can:\n"
            "- Ask about any Ayurveda, Siddha, or Unani code or disorder (*Amavata*, *Jwara*, *Shaqiqa*, *Kalancakappatai*, `AAA-1`)\n"
            "- **Upload a patient PDF or image** (using `📎` or inside **Patient Management**) and ask me to read and map its clinical findings\n"
            "- Explore WHO ICD-11 TM2 crosswalks and HL7 FHIR R4 `Condition` dual coding"
        )

    elif any(topic in msg for topic in ("how to use", "purpose of ayushbridge", "previous mapping", "where can i", "guide me", "show me how", "explain my mapping", "terminology mapping work", "how does terminology", "find a terminology", "troubleshoot")):
        sections.append(
            "### AYUSHBridge Platform Guide\n\n"
            "- **Terminology Search:** Search 7,358 NAMASTE codes in English, Sanskrit, Tamil, or Arabic/Urdu.\n"
            "- **Dual Coding Module:** Bind NAMASTE diagnoses to ICD-11 TM2 & Biomedical MMS codes.\n"
            "- **Patient Management & Document OCR:** Upload patient PDFs or report images and link consultations to ABHA IDs.\n"
            "- **FHIR R4 Generator:** Export validated NRCES `Condition` and Patient `Bundle` JSON resources.\n"
            "- **Activity Centre:** Review recent searches, saved terms, and AI conversations."
        )

    elif any(topic in msg for topic in ("corresponding", "namaste and icd-11", "crosswalk")):
        sections.append(
            "AYUSHBridge stores **1,403 harmonized concept mappings** connecting NAMASTE codes to WHO ICD-11 TM2 across Ayurveda (NAMC), Siddha (NSMC), and Unani (NUMC)."
        )

    elif not uploaded_docs and not patient_ctx:
        status_label = "no_match"
        sections.append(
            f"No matching concept was found in the authorized 7,358 NAMASTE morbidity codes or WHO ICD-11 Chapter 26 database for: `{raw_query}`.\n\n"
            "To preserve clinical safety, AYUSHBridge's Local SLM will not fabricate diagnosis codes. Try a Morbidity code (`AAA-1`, `EC-3`, `A-2`, `BD`), English symptom, or attach a patient PDF/image."
        )

    # 3. Supplemental Internet Information Section (if retrieved)
    if web_sources:
        web_lines = ["### Supplemental Information from Internet *(Un-coded Background Reference)*"]
        for src in web_sources[:3]:
            web_lines.append(f"- **[{src['title']}]({src['url']})** *({src['source']})*: {src['summary']}")
        sections.append("\n".join(web_lines))
        grounding_parts.append(f"Web Enrichment ({len(web_sources)} source(s))")

    # 4. Multi-turn context hint if continuation
    if conversation_history and status_label == "success" and len(sections) == 1:
        sections.append(f"_Context preserved across {len(conversation_history)} prior turn(s) in this session._")

    return "\n\n".join(sections), " + ".join(grounding_parts), status_label


async def _try_ollama_local_slm(
    *,
    raw_query: str,
    draft_answer: str,
    suggested: List[Dict[str, Any]],
    uploaded_docs: List[Dict[str, Any]],
    web_sources: List[Dict[str, str]],
) -> Optional[Tuple[str, str]]:
    """Optional local Ollama SLM refinement when LOCAL_SLM_PROVIDER is 'ollama' or 'auto'."""
    provider = (settings.LOCAL_SLM_PROVIDER or "db_slm").strip().lower()
    if provider not in {"ollama", "auto"}:
        return None
    base_url = (settings.LOCAL_SLM_BASE_URL or "http://127.0.0.1:11434").rstrip("/")
    model = (settings.LOCAL_SLM_MODEL or "qwen2.5:1.5b").strip()
    if model == "ayushbridge-db-slm-v1":
        model = "qwen2.5:1.5b"

    prompt = (
        "You are AYUSHBridge's local clinical terminology assistant. Rewrite and synthesize the following "
        "DATABASE-VERIFIED facts, UPLOADED DOCUMENT findings, and INTERNET BACKGROUND notes clearly in Markdown. "
        "CRITICAL RULE: Never alter or invent any NAMASTE or ICD-11 code not present below.\n\n"
        f"Question: {raw_query}\n\n"
        f"Verified Draft Facts:\n{draft_answer}\n"
    )
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=0.5, read=10.0, write=3.0, pool=2.0)) as client:
            resp = await client.post(
                f"{base_url}/api/generate",
                json={"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0.2}},
            )
            if resp.status_code == 200:
                text = (resp.json().get("response") or "").strip()
                if text:
                    return text, f"Ollama ({model})"
    except Exception:
        return None
    return None


async def run_local_slm_pipeline(
    *,
    raw_query: str,
    user_id: str,
    tenant_id: str,
    role: str,
    context_code: str = "",
    context_mapping: Optional[Dict[str, Any]] = None,
    patient_id: Optional[str] = None,
    document_ids: Optional[List[str]] = None,
    include_web_info: bool = True,
    conversation_history: Optional[List[Dict[str, str]]] = None,
    learning_mode: bool = False,
    web_fetcher=None,
) -> Dict[str, Any]:
    """Run complete Local SLM + Database RAG + PDF/Image Reader + Web Enrichment pipeline."""
    from backend.services.document_reader import get_documents_for_ai_context
    from backend.services.web_enrichment_service import fetch_web_enrichment

    uploaded_docs = get_documents_for_ai_context(
        tenant_id=tenant_id,
        role=role,
        user_id=user_id,
        patient_id=patient_id,
        document_ids=document_ids,
    )
    patient_ctx = _load_patient_ehr_context(patient_id, tenant_id, role) if patient_id else None

    suggested, is_standards_or_guide, enriched_mapping = retrieve_grounded_concepts(
        raw_query=raw_query,
        context_code=context_code,
        context_mapping=context_mapping,
        uploaded_docs=uploaded_docs,
    )

    web_sources: List[Dict[str, str]] = []
    if include_web_info and not _is_greeting_only(raw_query):
        fetcher = web_fetcher or fetch_web_enrichment
        web_sources = await fetcher(
            question=raw_query,
            retrieved_concepts=suggested,
            enabled=include_web_info,
        )

    answer, grounding, status_label = _compose_database_slm_answer(
        raw_query=raw_query,
        suggested=suggested,
        enriched_mapping=enriched_mapping,
        patient_ctx=patient_ctx,
        uploaded_docs=uploaded_docs,
        web_sources=web_sources,
        conversation_history=conversation_history or [],
        learning_mode=learning_mode,
    )

    ollama_out = await _try_ollama_local_slm(
        raw_query=raw_query,
        draft_answer=answer,
        suggested=suggested,
        uploaded_docs=uploaded_docs,
        web_sources=web_sources,
    )
    if ollama_out:
        answer, ollama_label = ollama_out
        grounding = f"{grounding} + {ollama_label}"

    refs = [
        f"Ministry of AYUSH NAMASTE Portal ({settings.NAMASTE_SYSTEM_URI})",
        f"WHO ICD-11 Chapter 26 Traditional Medicine Module 2 ({settings.ICD11_TM2_SYSTEM_URI})",
        f"ABDM NRCES Condition StructureDefinition ({settings.NRCES_CONDITION_PROFILE})",
    ]
    for ws in web_sources[:3]:
        refs.append(f"{ws['source']}: {ws['title']} ({ws['url']})")

    doc_summaries = [
        {
            "id": d["id"],
            "filename": d["filename"],
            "patient_id": d.get("patient_id"),
            "extraction_method": d.get("extraction_method"),
            "page_count": d.get("page_count", 1),
            "detected_codes_count": len(d.get("detected_codes") or []),
        }
        for d in uploaded_docs
    ]

    prompt_ctx = f"{raw_query} {' '.join(d.get('extracted_preview', '') for d in uploaded_docs)}"
    token_usage = _estimate_token_usage(prompt_ctx, answer)

    return {
        "answer": answer,
        "grounding": grounding,
        "status_label": status_label,
        "suggested": suggested,
        "refs": refs,
        "web_sources": web_sources,
        "analyzed_documents": doc_summaries,
        "token_usage": token_usage,
    }


async def stream_answer_chunks(answer: str, chunk_words: int = 8) -> AsyncIterator[str]:
    """Yield word-paced chunks for smooth SSE streaming without cutting Markdown links abruptly."""
    words = (answer or "").split(" ")
    for i in range(0, len(words), chunk_words):
        yield " ".join(words[i:i + chunk_words]) + (" " if i + chunk_words < len(words) else "")
