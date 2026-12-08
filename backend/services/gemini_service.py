"""
Gemini API Client Service for AYUSHBridge Grounded Clinical Assistant.

Uses the Gemini REST API (`generativelanguage.googleapis.com`) over `httpx`
with strict terminology grounding to NAMASTE, WHO ICD-11 TM2, and ABDM FHIR R4
records retrieved from the local SQLite database.
"""

import json
import logging
import os
import re
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx

from backend.config import settings

logger = logging.getLogger(__name__)

_GEMINI_COOLDOWN_UNTIL: Dict[str, float] = {}
_GEMINI_COOLDOWN_SECONDS = 30.0
_ABHA_RE = re.compile(r"\b\d{2}[-\s]?\d{4}[-\s]?\d{4}[-\s]?\d{4}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[-\s]?)?[6-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def reset_gemini_cooldown() -> None:
    """Clear negative-cache network cooldown (used in tests or diagnostics)."""
    _GEMINI_COOLDOWN_UNTIL.clear()


def _scrub_external_prompt(text: str) -> str:
    """Redact potential patient PII (ABHA IDs, phones, emails) before external LLM calls."""
    if not text:
        return ""
    scrubbed = _ABHA_RE.sub("[ABHA-REDACTED]", text)
    scrubbed = _PHONE_RE.sub("[PHONE-REDACTED]", scrubbed)
    scrubbed = _EMAIL_RE.sub("[EMAIL-REDACTED]", scrubbed)
    return scrubbed


def _is_native_httpx_client() -> bool:
    mod = getattr(httpx.AsyncClient, "__module__", "")
    return mod == "httpx" or mod.startswith("httpx.")


def _in_cooldown(api_key: str) -> bool:
    if not _is_native_httpx_client():
        return False
    return time.monotonic() < _GEMINI_COOLDOWN_UNTIL.get(api_key, 0.0)


def _mark_cooldown(api_key: str) -> None:
    if _is_native_httpx_client():
        _GEMINI_COOLDOWN_UNTIL[api_key] = time.monotonic() + _GEMINI_COOLDOWN_SECONDS

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
FALLBACK_GEMINI_MODELS = (
    "gemini-flash-lite-latest",
    "gemini-2.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-flash-latest",
)
_DEPRECATED_MODELS = {"", "gemini-3.5-flash"}

SYSTEM_INSTRUCTION = (
    "You are the AYUSHBridge Intelligent Clinical Terminology & Platform Assistant, supporting "
    "Indian traditional medicine practitioners (Ayurveda, Siddha, Unani), doctors, researchers, "
    "and administrators.\n"
    "Follow these strict grounding, documentation, and clinical safety rules:\n"
    "1. TERMINOLOGY GROUNDING: When database terminology records are provided in the prompt, cite ONLY "
    "those exact NAMASTE codes, native scripts, WHO ICD-11 TM2 codes, Biomedical MMS equivalents, "
    "and verification statuses. Never invent, alter, or guess clinical codes.\n"
    "2. ZERO CODE HALLUCINATION: If a user asks about a specific disease/code and the prompt states "
    "zero matching terminology records were found in the database, clearly state that no exact match "
    "was found in AYUSHBridge's current registry and suggest trying the standardized Sanskrit/Siddha/Unani "
    "term, morbid code (e.g. EC-3, AAE-16, A-2, BD), or English symptom in Terminology Search.\n"
    "3. AI VS VERIFIED DISTINCTION: Clearly note whether a mapping is verified/approved or pending expert review.\n"
    "4. PLATFORM & STANDARDS GUIDE: When users ask about WHO ICD-11 TM2, NAMASTE, HL7 FHIR R4 Condition "
    "dual-coding profiles, NRCES ABDM guidelines, or using AYUSHBridge tools (Terminology Search, Dual Coding, "
    "FHIR R4 Generator, Patient ABHA Management, Learning Centre, Activity Centre), give a clear, practical, "
    "structured explanation grounded in the provided platform specification context.\n"
    "5. CLINICAL BOUNDARY: Never diagnose an individual patient, prescribe medicines/dosages, or claim to "
    "replace qualified clinicians.\n"
    "6. FORMATTING: Write crisp, readable Markdown using short sections, bullet points, comparison tables "
    "when comparing systems/codes, and inline backticks for all codes (`AAA-1`, `SR11`, `Condition.code.coding`)."
)


def get_gemini_api_key() -> str:
    """Return the active Gemini API key from environment or settings."""
    return (os.getenv("GEMINI_API_KEY") or settings.GEMINI_API_KEY or "").strip()


def get_gemini_model() -> str:
    """Return the configured active Gemini model name, normalizing retired defaults."""
    model = (os.getenv("GEMINI_MODEL") or settings.GEMINI_MODEL or "").strip()
    if model in _DEPRECATED_MODELS:
        return "gemini-flash-lite-latest"
    return model


def is_gemini_configured() -> bool:
    """Check whether a non-empty Gemini API key is configured."""
    return bool(get_gemini_api_key())


def _format_retrieved_context(
    retrieved_concepts: List[Dict[str, Any]],
    context_code: str = "",
    current_view: str = "",
    context_mapping: Optional[Dict[str, Any]] = None,
    learning_mode: bool = False,
) -> str:
    """Format retrieved SQLite FTS5 / crosswalk concepts and UI context into a grounding block."""
    blocks: List[str] = []

    if current_view:
        blocks.append(f"Current User Portal Section: {current_view}")
    if learning_mode:
        blocks.append("Interaction Mode: Learning / Educational Tutor (explain concepts step-by-step clearly).")

    if context_mapping:
        blocks.append(
            "Focused Mapping Under Review:\n"
            f"- Source Terminology: {context_mapping.get('source_display', 'N/A')} "
            f"(NAMASTE: {context_mapping.get('source_code', 'N/A')}, System: {context_mapping.get('system_type', 'AYUSH')})\n"
            f"- Target Classification: {context_mapping.get('target_display', 'N/A')} "
            f"(ICD-11 TM2: {context_mapping.get('target_code', 'N/A')})\n"
            f"- Biomedical Equivalent: {context_mapping.get('biomedical', 'None')}\n"
            f"- Mapping Relationship: {context_mapping.get('equivalence', 'related')}\n"
            f"- Calculated System Confidence: {context_mapping.get('confidence_display', 'Not calculated')}\n"
            f"- Verification Status: {context_mapping.get('verification_status', 'unverified')}"
        )

    if not retrieved_concepts:
        ctx = (
            "Platform & Standards Reference (Verified AYUSHBridge Specs):\n"
            f"- Registry Inventory: 7,358 official NAMASTE codes (Ayurveda, Siddha, Unani), "
            f"1,120 WHO ICD-11 Chapter 26 TM2 concepts, 1,403 harmonized crosswalk mappings.\n"
            f"- System URIs: NAMASTE=`{settings.NAMASTE_SYSTEM_URI}`, "
            f"WHO ICD-11 TM2=`{settings.ICD11_TM2_SYSTEM_URI}`, "
            f"ABDM NRCES Condition Profile=`{settings.NRCES_CONDITION_PROFILE}`.\n"
            "- Verified Portal Sections: Practitioner Dashboard, Terminology Search, AI Clinical Assistant, "
            "Dual Coding Module, FHIR R4 Generator, Patient Management (ABHA), Activity Centre, Learning Centre, "
            "Profile & Preferences, and Help & Support.\n"
            "- Note: Zero specific disease/code records from `concept_mappings` matched this query directly; "
            "do NOT fabricate NAMASTE or TM2 codes unless answering general architecture/standards questions using only official overview examples if needed."
        )
        if context_code:
            ctx += f"\n- Active workspace context code: {context_code}"
        blocks.append(ctx)
        return "\n".join(blocks)

    lines = ["Authorized AYUSHBridge Terminology Database Matches:"]
    for idx, c in enumerate(retrieved_concepts[:5], start=1):
        line = (
            f"{idx}. System: {c.get('system', 'AYUSH')} | "
            f"NAMASTE Code: {c.get('namaste_code', 'N/A')} | "
            f"Term: {c.get('namaste_display', 'N/A')}"
        )
        if c.get("native_script"):
            line += f" | Native Script: {c['native_script']}"
        line += (
            f" | ICD-11 TM2: {c.get('tm2_code', 'Pending Review')} "
            f"({c.get('tm2_display', '')})"
        )
        if c.get("biomedical") and c.get("biomedical") != "None":
            line += f" | Biomedical MMS: {c['biomedical']}"
        if c.get("verification_status"):
            line += f" | Verification Status: {c['verification_status']}"
        if c.get("definition"):
            line += f" | Definition: {c['definition'][:300]}"
        lines.append(line)

    if context_code:
        lines.append(f"Active workspace context code: {context_code}")
    blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _extract_candidate_text(payload: Dict[str, Any], strip_result: bool = True) -> Optional[str]:
    """Extract generated text from a Gemini response, ignoring hidden thinking parts."""
    candidates = payload.get("candidates") or []
    if not candidates:
        return None
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text_chunks = [
        p.get("text", "")
        for p in parts
        if isinstance(p, dict) and p.get("text") and not p.get("thought")
    ]
    if not text_chunks:
        return None
    combined = "\n".join(text_chunks) if len(text_chunks) > 1 else text_chunks[0]
    if strip_result:
        combined = combined.strip()
        return combined or None
    return combined if combined != "" else None


def _extract_token_usage(payload: Dict[str, Any]) -> Optional[Dict[str, int]]:
    """Extract token usage counts when returned by Gemini usageMetadata."""
    meta = payload.get("usageMetadata")
    if not isinstance(meta, dict):
        return None
    return {
        "prompt_tokens": int(meta.get("promptTokenCount", 0) or 0),
        "candidates_tokens": int(meta.get("candidatesTokenCount", 0) or 0),
        "total_tokens": int(meta.get("totalTokenCount", 0) or 0),
    }


def _build_gemini_request_body(
    question: str,
    retrieved_concepts: List[Dict[str, Any]],
    conversation_history: Optional[List[Dict[str, str]]] = None,
    context_code: str = "",
    current_view: str = "",
    context_mapping: Optional[Dict[str, Any]] = None,
    learning_mode: bool = False,
) -> Dict[str, Any]:
    contents: List[Dict[str, Any]] = []
    if conversation_history:
        for turn in conversation_history[-6:]:
            q_text = _scrub_external_prompt((turn.get("question") or "").strip())
            a_text = _scrub_external_prompt((turn.get("response") or "").strip())
            if q_text:
                contents.append({"role": "user", "parts": [{"text": q_text}]})
            if a_text:
                contents.append({"role": "model", "parts": [{"text": a_text[:1200]}]})

    grounding_block = _format_retrieved_context(
        retrieved_concepts,
        context_code=context_code,
        current_view=current_view,
        context_mapping=context_mapping,
        learning_mode=learning_mode,
    )
    user_prompt = (
        f"Context from AYUSHBridge Database:\n{grounding_block}\n\n"
        f"User Question:\n{_scrub_external_prompt(question)}"
    )
    contents.append({"role": "user", "parts": [{"text": user_prompt}]})

    return {
        "system_instruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
        "contents": contents,
        "generationConfig": {
            "temperature": 0.25,
            "maxOutputTokens": 1600,
        },
    }


def _http_timeout(read_seconds: float, connect_seconds: float = 6.0) -> httpx.Timeout:
    return httpx.Timeout(connect=connect_seconds, read=read_seconds, write=10.0, pool=5.0)


async def generate_grounded_gemini_result(
    question: str,
    retrieved_concepts: List[Dict[str, Any]],
    conversation_history: Optional[List[Dict[str, str]]] = None,
    context_code: str = "",
    current_view: str = "",
    context_mapping: Optional[Dict[str, Any]] = None,
    learning_mode: bool = False,
    timeout_seconds: float = 8.0,
) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, int]]]:
    """Return `(text, model_used, token_usage)` or `(None, None, None)` on fallback."""
    api_key = get_gemini_api_key()
    if not api_key or _in_cooldown(api_key):
        return None, None, None

    primary_model = get_gemini_model()
    candidate_models = [primary_model] + [m for m in FALLBACK_GEMINI_MODELS if m != primary_model]
    body = _build_gemini_request_body(
        question=question,
        retrieved_concepts=retrieved_concepts,
        conversation_history=conversation_history,
        context_code=context_code,
        current_view=current_view,
        context_mapping=context_mapping,
        learning_mode=learning_mode,
    )
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }

    try:
        async with httpx.AsyncClient(timeout=_http_timeout(timeout_seconds, connect_seconds=3.0)) as client:
            for model in candidate_models:
                endpoint = f"{GEMINI_API_BASE}/{model}:generateContent"
                try:
                    resp = await client.post(endpoint, json=body, headers=headers)
                    if resp.status_code in (404, 429, 503):
                        logger.warning("Gemini model %s returned HTTP %s; trying fallback model.", model, resp.status_code)
                        continue
                    resp.raise_for_status()
                    payload = resp.json()
                    text = _extract_candidate_text(payload)
                    if text:
                        return text, model, _extract_token_usage(payload)
                except httpx.ConnectError as exc:
                    _mark_cooldown(api_key)
                    logger.warning("Gemini network unreachable (%s); caching offline cooldown.", exc)
                    return None, None, None
                except (httpx.TimeoutException, httpx.HTTPError) as exc:
                    logger.warning("Gemini model %s failed; trying fallback model: %s", model, exc)
                    continue
        return None, None, None
    except Exception as exc:
        logger.warning("Gemini API call failed, using deterministic fallback: %s", exc)
        return None, None, None


async def generate_grounded_gemini_response(
    question: str,
    retrieved_concepts: List[Dict[str, Any]],
    conversation_history: Optional[List[Dict[str, str]]] = None,
    context_code: str = "",
    current_view: str = "",
    context_mapping: Optional[Dict[str, Any]] = None,
    learning_mode: bool = False,
    timeout_seconds: float = 15.0,
) -> Optional[str]:
    """Compatibility wrapper returning generated response text or None."""
    text, _, _ = await generate_grounded_gemini_result(
        question=question,
        retrieved_concepts=retrieved_concepts,
        conversation_history=conversation_history,
        context_code=context_code,
        current_view=current_view,
        context_mapping=context_mapping,
        learning_mode=learning_mode,
        timeout_seconds=timeout_seconds,
    )
    return text


async def stream_grounded_gemini_response(
    question: str,
    retrieved_concepts: List[Dict[str, Any]],
    conversation_history: Optional[List[Dict[str, str]]] = None,
    context_code: str = "",
    current_view: str = "",
    context_mapping: Optional[Dict[str, Any]] = None,
    learning_mode: bool = False,
    timeout_seconds: float = 20.0,
) -> AsyncIterator[Dict[str, Any]]:
    """
    Stream text chunks from Gemini `streamGenerateContent?alt=sse`.
    Yields dicts: `{"type": "chunk", "text": ..., "model": ...}` and optional
    `{"type": "usage", "usage": ..., "model": ...}`. Yields nothing on failure.
    """
    api_key = get_gemini_api_key()
    if not api_key or _in_cooldown(api_key):
        return

    primary_model = get_gemini_model()
    candidate_models = [primary_model] + [m for m in FALLBACK_GEMINI_MODELS if m != primary_model]
    body = _build_gemini_request_body(
        question=question,
        retrieved_concepts=retrieved_concepts,
        conversation_history=conversation_history,
        context_code=context_code,
        current_view=current_view,
        context_mapping=context_mapping,
        learning_mode=learning_mode,
    )
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }

    try:
        async with httpx.AsyncClient(timeout=_http_timeout(timeout_seconds)) as client:
            for model in candidate_models:
                endpoint = f"{GEMINI_API_BASE}/{model}:streamGenerateContent?alt=sse"
                emitted_any = False
                last_usage = None
                try:
                    async with client.stream("POST", endpoint, json=body, headers=headers) as resp:
                        if resp.status_code in (404, 429, 503):
                            logger.warning("Gemini stream model %s returned HTTP %s; trying fallback.", model, resp.status_code)
                            continue
                        resp.raise_for_status()
                        async for line in resp.aiter_lines():
                            if not line or not line.startswith("data:"):
                                continue
                            raw = line[5:].strip()
                            if not raw or raw == "[DONE]":
                                continue
                            try:
                                payload = json.loads(raw)
                            except json.JSONDecodeError:
                                continue
                            chunk_text = _extract_candidate_text(payload, strip_result=False)
                            if chunk_text:
                                emitted_any = True
                                yield {"type": "chunk", "text": chunk_text, "model": model}
                            usage = _extract_token_usage(payload)
                            if usage:
                                last_usage = usage
                        if emitted_any:
                            if last_usage:
                                yield {"type": "usage", "usage": last_usage, "model": model}
                            return
                except (httpx.TimeoutException, httpx.HTTPError) as exc:
                    if emitted_any:
                        # Do not start a second model and append a duplicate answer mid-stream
                        logger.warning("Gemini stream model %s ended mid-stream (%s); keeping partial response.", model, exc)
                        if last_usage:
                            yield {"type": "usage", "usage": last_usage, "model": model}
                        return
                    logger.warning("Gemini stream model %s failed before first token: %s", model, exc)
                    continue
    except Exception as exc:
        logger.warning("Gemini streaming failed, caller will fall back: %s", exc)
