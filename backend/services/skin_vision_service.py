"""
AYUSHBridge AI Skin & Rash Vision Assessment Service.

Architecture:
1. Immediate Emergency Screening (<1ms): Evaluates breathing difficulty, tongue/throat
   swelling, facial swelling, dizziness, severe pain, widespread blistering, or fever +
   rapid spread BEFORE any AI model call so patients never wait during emergencies.
2. Image Quality Inspection (`Pillow` + `numpy`): Validates image bytes, resolution,
   exposure/lighting brightness, and sharpness before sending to a vision model.
3. Multimodal Vision AI Integration: Configurable provider (`gemini`, `openai_compatible`,
   `ollama_vision`, `auto`) via env vars (`VISION_AI_*`). Never fabricates AI findings
   when an API key / model is missing or patient consent is absent.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
from PIL import Image, ImageOps

from backend.config import resolve_data_dir, settings
from backend.data.healthcare_db import ensure_runtime_schema, get_db_connection
from backend.services.assistant_store import sanitize_ai_text

logger = logging.getLogger("ayushbridge.skin_vision")

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
SKIN_UPLOAD_DIR = os.path.join(resolve_data_dir(), "uploads", "skin")

ALLOWED_SKIN_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

SKIN_DISCLAIMER = (
    "Preliminary AI educational skin assessment only — NOT a confirmed medical diagnosis. "
    "Photographs alone cannot distinguish many visually similar skin conditions. "
    "Do not start, stop, or change prescription medications based solely on an image."
)

_EMERGENCY_FLAG_LABELS = {
    "difficulty_breathing": "Difficulty breathing or shortness of breath",
    "tongue_or_throat_swelling": "Swelling of the tongue, lips, or throat",
    "severe_pain_or_blistering": "Widespread painful blisters, open sores, or skin peeling",
    "dizziness_or_fainting": "Dizziness, confusion, or fainting",
    "rapidly_worsening_with_fever": "Rapidly worsening rash accompanied by high fever or severe illness",
}


def get_vision_provider_status() -> Dict[str, Any]:
    """Return non-secret configuration status of the Vision-Capable AI provider."""
    provider = (os.getenv("VISION_AI_PROVIDER") or settings.VISION_AI_PROVIDER or "auto").strip().lower()
    enabled = (os.getenv("VISION_AI_ENABLED") or ("true" if settings.VISION_AI_ENABLED else "false")).strip().lower() != "false"
    model = (os.getenv("VISION_AI_MODEL") or settings.VISION_AI_MODEL or "gemini-2.5-flash").strip()
    explicit_key = (os.getenv("VISION_AI_API_KEY") or settings.VISION_AI_API_KEY or "").strip()
    gemini_key = (os.getenv("GEMINI_API_KEY") or settings.GEMINI_API_KEY or "").strip()
    base_url = (os.getenv("VISION_AI_BASE_URL") or settings.VISION_AI_BASE_URL or "").strip()

    if not enabled or provider == "disabled":
        return {"configured": False, "provider": "disabled", "model": model, "reason": "Vision AI is disabled in server configuration."}

    if provider in ("gemini", "auto") and (explicit_key or gemini_key):
        return {"configured": True, "provider": "gemini", "model": model or "gemini-2.5-flash", "reason": "Gemini multimodal vision configured."}
    if provider == "openai_compatible" and explicit_key and base_url:
        return {"configured": True, "provider": "openai_compatible", "model": model, "reason": "OpenAI-compatible vision API configured."}
    if provider == "ollama_vision":
        return {"configured": True, "provider": "ollama_vision", "model": model or "llama3.2-vision", "reason": "Local Ollama vision endpoint configured."}

    return {
        "configured": False,
        "provider": provider,
        "model": model,
        "reason": "Vision-capable AI key is not configured (set VISION_AI_API_KEY / GEMINI_API_KEY or VISION_AI_PROVIDER=ollama_vision).",
    }


def screen_skin_emergency(
    *,
    emergency_flags: Optional[Dict[str, bool]] = None,
    symptoms: Optional[Dict[str, Any]] = None,
    free_text: str = "",
) -> Tuple[bool, List[str]]:
    """Evaluate serious allergy / anaphylaxis / severe infection warning signs immediately."""
    reasons: List[str] = []
    flags = emergency_flags or {}
    sym = symptoms or {}

    for key, label in _EMERGENCY_FLAG_LABELS.items():
        if flags.get(key):
            reasons.append(label)

    if sym.get("fever") and sym.get("spreading") and sym.get("severe_pain"):
        reasons.append("Fever with rapidly spreading painful skin rash")

    low = (free_text or "").lower()
    if any(k in low for k in ("can't breathe", "cannot breathe", "difficulty breathing", "trouble breathing", "shortness of breath")):
        reasons.append("Reported breathing difficulty")
    if any(k in low for k in ("tongue swell", "throat swell", "swollen tongue", "throat closing", "lips swollen")):
        reasons.append("Reported lip, tongue, or throat swelling")
    if any(k in low for k in ("fainting", "passed out", "unconscious", "anaphylaxis")):
        reasons.append("Reported severe systemic or anaphylaxis symptom")

    deduped = list(dict.fromkeys(reasons))
    return bool(deduped), deduped


def inspect_and_store_skin_image(raw_bytes: bytes, filename: str, content_type: str = "") -> Dict[str, Any]:
    """Validate image safety/format, inspect resolution/brightness/sharpness, and save privately."""
    if not raw_bytes:
        raise ValueError("Uploaded skin image is empty.")
    max_bytes = max(1, settings.UPLOAD_MAX_MB) * 1024 * 1024
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"Image exceeds {settings.UPLOAD_MAX_MB} MB size limit.")

    base_name = os.path.basename((filename or "skin_photo.jpg").strip()) or "skin_photo.jpg"
    _, ext = os.path.splitext(base_name)
    ext = ext.lower()
    if ext not in ALLOWED_SKIN_EXTS:
        if "png" in (content_type or "").lower():
            ext = ".png"
        elif "webp" in (content_type or "").lower():
            ext = ".webp"
        elif "jpeg" in (content_type or "").lower() or "jpg" in (content_type or "").lower():
            ext = ".jpg"
        else:
            raise ValueError("Unsupported skin image format. Upload PNG, JPG/JPEG, or WEBP photographs.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            width, height = img.size
            arr = np.asarray(img, dtype=np.float32)
            # Resize normalized copy for vision API efficiency (max 1024px side)
            resized = img.copy()
            resized.thumbnail((1024, 1024))
            out_buf = io.BytesIO()
            resized.save(out_buf, format="JPEG", quality=88)
            norm_bytes = out_buf.getvalue()
    except Exception as exc:
        raise ValueError(f"Unable to decode uploaded image safely: {exc}")

    # Objective lighting & sharpness checks
    gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    brightness = float(np.mean(gray))
    gx = np.abs(np.diff(gray, axis=1)).mean() if width > 2 else 0.0
    gy = np.abs(np.diff(gray, axis=0)).mean() if height > 2 else 0.0
    sharpness = float((gx + gy) / 2.0)

    issues: List[str] = []
    if width < 160 or height < 160:
        issues.append(f"Image resolution is low ({width}x{height}px); move closer for clear detail.")
    if brightness < 30.0:
        issues.append("Lighting is very dark; take the photo in bright, indirect natural or room light.")
    elif brightness > 242.0:
        issues.append("Image is washed out / overexposed; avoid direct camera flash glare.")
    if sharpness < 1.2:
        issues.append("Image appears blurry or lacks surface detail; hold steady and focus on the affected skin.")

    os.makedirs(SKIN_UPLOAD_DIR, exist_ok=True)
    img_id = f"skin-{uuid.uuid4().hex[:10]}"
    rel_path = os.path.join("data", "uploads", "skin", f"{img_id}.jpg")
    abs_path = os.path.join(_PROJECT_ROOT, rel_path)
    with open(abs_path, "wb") as fh:
        fh.write(norm_bytes)

    return {
        "id": img_id,
        "filename": base_name[:120],
        "rel_path": rel_path,
        "abs_path": abs_path,
        "mime_type": "image/jpeg",
        "width": width,
        "height": height,
        "brightness": round(brightness, 1),
        "sharpness": round(sharpness, 2),
        "quality_ok": len(issues) == 0,
        "quality_issues": issues,
        "b64_jpeg": base64.b64encode(norm_bytes).decode("ascii"),
    }


def _build_vision_prompt(
    *,
    body_area: str,
    duration_text: str,
    symptoms: Dict[str, Any],
    allergies_text: str,
    medications_text: str,
    language: str = "en",
) -> str:
    sym_list = [k.replace("_", " ") for k, v in symptoms.items() if v is True]
    notes = sanitize_ai_text(str(symptoms.get("notes") or ""))
    return (
        "You are a cautious clinical dermatology triage & patient-education assistant.\n"
        "Analyze the attached patient skin/rash photograph(s) together with the reported clinical context.\n"
        "STRICT RULES:\n"
        "1. NEVER diagnose definitively or invent lab/biopsy findings.\n"
        "2. NEVER recommend starting, stopping, or changing prescription medications.\n"
        "3. State uncertainty clearly and explain that visually similar rashes require clinician examination.\n"
        "4. If image lighting/focus/framing is insufficient to assess the rash reliably, set image_clarity_sufficient=false.\n"
        f"5. Output crisp, compassionate language suitable for a patient (preferred language: {language}).\n\n"
        f"Patient Context (PII omitted):\n"
        f"- Affected Body Area: {sanitize_ai_text(body_area)}\n"
        f"- Started / Duration: {sanitize_ai_text(duration_text)}\n"
        f"- Reported Characteristics: {', '.join(sym_list) if sym_list else 'None selected'}\n"
        f"- Allergies: {sanitize_ai_text(allergies_text) or 'None reported'}\n"
        f"- Current Medications: {sanitize_ai_text(medications_text) or 'None reported'}\n"
        f"- Additional Patient Notes: {notes or 'None'}\n\n"
        "Respond ONLY with valid JSON matching this exact schema:\n"
        "{\n"
        '  "image_clarity_sufficient": true,\n'
        '  "clarity_feedback": "",\n'
        '  "visible_findings": {\n'
        '    "redness_inflammation": "...",\n'
        '    "distribution_pattern": "...",\n'
        '    "bumps_spots_or_papules": "...",\n'
        '    "blisters_or_vesicles": "...",\n'
        '    "scaling_and_dryness": "...",\n'
        '    "swelling": "...",\n'
        '    "discoloration": "...",\n'
        '    "estimated_affected_area": "..."\n'
        "  },\n"
        '  "possible_conditions": [{"name": "...", "likelihood_note": "Low-to-moderate visual similarity", "why_relevant": "..."}],\n'
        '  "alternative_explanations": ["..."],\n'
        '  "warning_signs": ["..."],\n'
        '  "recommended_next_steps": ["..."],\n'
        '  "urgency_level": "routine | prompt | emergency",\n'
        '  "urgency_explanation": "...",\n'
        '  "confidence_note": "Educational visual observation only — confidence is limited without physical exam/dermoscopic review.",\n'
        '  "doctor_followup_questions": ["..."]\n'
        "}"
    )


def _extract_json_from_text(raw: str) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    cleaned = raw.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if m:
        cleaned = m.group(1).strip()
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except Exception:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                obj = json.loads(cleaned[start:end + 1])
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
    return None


async def _call_vision_model(images: List[Dict[str, Any]], prompt: str) -> Tuple[Optional[Dict[str, Any]], str, str, Optional[str]]:
    """Invoke configured vision AI provider (`gemini`, `openai_compatible`, `ollama_vision`)."""
    st = get_vision_provider_status()
    if not st["configured"]:
        return None, st["provider"], st["model"], st["reason"]

    provider = st["provider"]
    model = st["model"]
    timeout = httpx.Timeout(connect=5.0, read=settings.VISION_AI_TIMEOUT_SECONDS, write=15.0, pool=5.0)

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            if provider == "gemini":
                api_key = (os.getenv("VISION_AI_API_KEY") or settings.VISION_AI_API_KEY or os.getenv("GEMINI_API_KEY") or settings.GEMINI_API_KEY).strip()
                parts: List[Dict[str, Any]] = [{"text": prompt}]
                for im in images[:4]:
                    parts.append({"inline_data": {"mime_type": im["mime_type"], "data": im["b64_jpeg"]}})
                candidate_models = [model] + [m for m in ("gemini-2.5-flash", "gemini-flash-latest", "gemini-2.5-flash-lite") if m != model]
                for cand in candidate_models:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{cand}:generateContent"
                    resp = await client.post(
                        url,
                        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                        json={
                            "contents": [{"role": "user", "parts": parts}],
                            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1800, "responseMimeType": "application/json"},
                        },
                    )
                    if resp.status_code in (404, 429, 503):
                        continue
                    resp.raise_for_status()
                    payload = resp.json()
                    cands = payload.get("candidates") or []
                    if cands:
                        raw_parts = (cands[0].get("content") or {}).get("parts") or []
                        txt = "\n".join(p.get("text", "") for p in raw_parts if isinstance(p, dict) and p.get("text") and not p.get("thought"))
                        parsed = _extract_json_from_text(txt)
                        if parsed:
                            return parsed, "gemini", cand, None
                return None, "gemini", model, "Configured Gemini vision model returned unavailable or unparseable output."

            if provider == "openai_compatible":
                api_key = (os.getenv("VISION_AI_API_KEY") or settings.VISION_AI_API_KEY).strip()
                base_url = (os.getenv("VISION_AI_BASE_URL") or settings.VISION_AI_BASE_URL).rstrip("/")
                content_arr: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
                for im in images[:4]:
                    content_arr.append({"type": "image_url", "image_url": {"url": f"data:{im['mime_type']};base64,{im['b64_jpeg']}"}})
                resp = await client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"model": model, "messages": [{"role": "user", "content": content_arr}], "temperature": 0.2},
                )
                resp.raise_for_status()
                txt = (((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
                parsed = _extract_json_from_text(txt)
                if parsed:
                    return parsed, "openai_compatible", model, None
                return None, "openai_compatible", model, "Vision endpoint response could not be parsed."

            if provider == "ollama_vision":
                base_url = (os.getenv("VISION_AI_BASE_URL") or settings.LOCAL_SLM_BASE_URL or "http://127.0.0.1:11434").rstrip("/")
                resp = await client.post(
                    f"{base_url}/api/chat",
                    json={
                        "model": model,
                        "stream": False,
                        "messages": [{"role": "user", "content": prompt, "images": [im["b64_jpeg"] for im in images[:4]]}],
                    },
                )
                resp.raise_for_status()
                txt = ((resp.json().get("message") or {}).get("content")) or ""
                parsed = _extract_json_from_text(txt)
                if parsed:
                    return parsed, "ollama_vision", model, None
                return None, "ollama_vision", model, "Local Ollama vision output could not be parsed."
    except Exception as exc:
        logger.warning("Vision AI provider %s failed: %s", provider, type(exc).__name__)
        return None, provider, model, f"Vision AI service could not be reached ({type(exc).__name__})."

    return None, provider, model, "No supported vision provider active."


async def run_skin_rash_assessment(
    *,
    user_id: str,
    patient_id: Optional[str],
    image_files: List[Tuple[str, bytes, str]],
    body_area: str,
    duration_text: str,
    symptoms: Dict[str, Any],
    emergency_flags: Dict[str, bool],
    allergies_text: str = "",
    medications_text: str = "",
    consent_external_vision: bool = False,
    language: str = "en",
) -> Dict[str, Any]:
    """Run emergency screen -> image quality check -> consented vision AI -> persist assessment."""
    ensure_runtime_schema()
    assessment_id = f"skin-asmt-{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    helpline = settings.EMERGENCY_HELPLINE or "112"

    # 1. Immediate Emergency Screening BEFORE image upload wait or AI call
    is_emergency, emergency_reasons = screen_skin_emergency(
        emergency_flags=emergency_flags,
        symptoms=symptoms,
        free_text=str(symptoms.get("notes") or ""),
    )

    stored_images: List[Dict[str, Any]] = []
    for fname, raw_b, ctype in image_files[:4]:
        stored_images.append(inspect_and_store_skin_image(raw_b, fname, ctype))

    image_paths = [im["rel_path"] for im in stored_images]
    image_quality = [
        {
            "id": im["id"],
            "filename": im["filename"],
            "width": im["width"],
            "height": im["height"],
            "brightness": im["brightness"],
            "sharpness": im["sharpness"],
            "quality_ok": im["quality_ok"],
            "quality_issues": im["quality_issues"],
        }
        for im in stored_images
    ]

    if is_emergency:
        summary = {
            "status": "emergency",
            "urgency_level": "emergency",
            "emergency_helpline": helpline,
            "emergency_reasons": emergency_reasons,
            "emergency_action": (
                f"IMMEDIATE EMERGENCY MEDICAL ATTENTION ADVISED: Call emergency services ({helpline} in India or your local emergency number) "
                "or go to the nearest emergency department immediately. Do not wait for automated image analysis."
            ),
            "visible_findings": {},
            "possible_conditions": [],
            "alternative_explanations": [],
            "warning_signs": emergency_reasons,
            "recommended_next_steps": [
                f"Call {helpline} or go to the nearest emergency hospital immediately.",
                "Do not drive yourself if feeling dizzy or short of breath.",
                "Bring a list of current medications and recent exposures if safe to do so.",
            ],
            "doctor_followup_questions": [
                "Could this reaction represent anaphylaxis or severe drug hypersensitivity?",
                "What immediate airway or emergency stabilization is needed?",
            ],
            "confidence_note": "Emergency symptoms bypassed AI image waiting for immediate patient safety.",
            "disclaimer": SKIN_DISCLAIMER,
        }
        _save_skin_record(
            assessment_id, user_id, patient_id, body_area, duration_text, symptoms,
            allergies_text, medications_text, True, emergency_reasons, image_paths, image_quality,
            "emergency_triage", "safety_bypass", "emergency", "emergency", summary, now_iso
        )
        return _format_skin_response(assessment_id, body_area, duration_text, image_quality, summary, "emergency_triage", "safety_bypass", now_iso)

    if not stored_images:
        raise ValueError("Please upload or capture at least 1 skin/rash photograph.")

    # 2. Image Quality Gate (ask for retake if all photos fail basic lighting/sharpness/size)
    if all(not im["quality_ok"] for im in stored_images):
        all_issues = list(dict.fromkeys(issue for im in stored_images for issue in im["quality_issues"]))
        summary = {
            "status": "retake_requested",
            "urgency_level": "prompt" if (symptoms.get("fever") or symptoms.get("spreading")) else "routine",
            "clarity_feedback": "Uploaded photo quality is insufficient for reliable visual assessment. Please upload a clearer, well-lit, in-focus close-up photograph.",
            "quality_issues": all_issues,
            "visible_findings": {},
            "possible_conditions": [],
            "alternative_explanations": [],
            "warning_signs": [
                "Seek prompt medical care if you develop fever, spreading redness, severe pain, pus, or blisters.",
                f"Call {helpline} immediately if breathing trouble or lip/tongue swelling occurs.",
            ],
            "recommended_next_steps": all_issues + ["Retake the photo in bright indirect lighting about 15–25 cm from the skin area."],
            "doctor_followup_questions": ["Should this skin area be evaluated in person given the symptoms I noticed?"],
            "confidence_note": "Assessment paused because image lighting/sharpness/resolution check failed.",
            "disclaimer": SKIN_DISCLAIMER,
        }
        _save_skin_record(
            assessment_id, user_id, patient_id, body_area, duration_text, symptoms,
            allergies_text, medications_text, False, [], image_paths, image_quality,
            "quality_gate", "pillow_cv_check", "retake_requested", summary["urgency_level"], summary, now_iso
        )
        return _format_skin_response(assessment_id, body_area, duration_text, image_quality, summary, "quality_gate", "pillow_cv_check", now_iso)

    # 3. Consent & Vision Provider Gate (Never fake analysis if unconfigured or unconsented)
    st = get_vision_provider_status()
    if not consent_external_vision and st["provider"] in ("gemini", "openai_compatible"):
        summary = {
            "status": "consent_required",
            "urgency_level": "prompt" if (symptoms.get("fever") or symptoms.get("spreading")) else "routine",
            "configuration_message": "External multimodal Vision AI processing requires your explicit privacy consent before transmitting de-identified skin photographs.",
            "visible_findings": {},
            "possible_conditions": [],
            "alternative_explanations": [],
            "warning_signs": [
                "Fever, rapidly expanding redness, blistering, severe tenderness, or pus requires prompt medical review.",
                f"Call {helpline} immediately for facial/throat swelling or breathing difficulty.",
            ],
            "recommended_next_steps": [
                "Confirm consent to send your de-identified photo to the configured vision model, or share your uploaded photo directly with a clinician in Appointments / Find a Doctor.",
            ],
            "doctor_followup_questions": [
                f"What could be causing this rash on my {body_area} over {duration_text or 'recent days'}?",
                "Are any of my allergies or current medications contributing to this reaction?",
            ],
            "confidence_note": "No AI vision inference ran because external processing consent was not granted.",
            "disclaimer": SKIN_DISCLAIMER,
        }
        _save_skin_record(
            assessment_id, user_id, patient_id, body_area, duration_text, symptoms,
            allergies_text, medications_text, False, [], image_paths, image_quality,
            "consent_gate", "", "consent_required", summary["urgency_level"], summary, now_iso
        )
        return _format_skin_response(assessment_id, body_area, duration_text, image_quality, summary, "consent_gate", "", now_iso)

    prompt = _build_vision_prompt(
        body_area=body_area,
        duration_text=duration_text,
        symptoms=symptoms,
        allergies_text=allergies_text,
        medications_text=medications_text,
        language=language,
    )
    parsed, used_provider, used_model, error_msg = await _call_vision_model(stored_images, prompt)

    if not parsed:
        # Honest unavailable/configuration_required state — zero fabricated visual conditions
        status_val = "configuration_required" if not st["configured"] else "unavailable"
        urgency = "prompt" if (symptoms.get("fever") or symptoms.get("spreading")) else "routine"
        summary = {
            "status": status_val,
            "urgency_level": urgency,
            "configuration_message": error_msg or st["reason"],
            "visible_findings": {},
            "possible_conditions": [],
            "alternative_explanations": [],
            "warning_signs": [
                "Seek prompt medical attention if you notice fever, rapidly spreading warmth/redness, oozing/pus, blisters, or severe pain.",
                f"Call {helpline} immediately for difficulty breathing or swelling of lips, tongue, or throat.",
            ],
            "recommended_next_steps": [
                "Your photographs passed basic image quality checks and have been saved safely to your record.",
                "Because the Vision AI model is not currently configured/reachable, do not rely on automated guesses—share this assessment with a doctor for visual examination.",
            ],
            "doctor_followup_questions": [
                f"Could my symptoms on {body_area} ({duration_text or 'recent onset'}) be contact dermatitis, infection, or an inflammatory rash?",
                "Do I need a physical dermatology exam or patch testing?",
            ],
            "confidence_note": "Automated vision analysis unavailable; no visual diagnosis was fabricated.",
            "disclaimer": SKIN_DISCLAIMER,
        }
        _save_skin_record(
            assessment_id, user_id, patient_id, body_area, duration_text, symptoms,
            allergies_text, medications_text, False, [], image_paths, image_quality,
            used_provider, used_model, status_val, urgency, summary, now_iso
        )
        return _format_skin_response(assessment_id, body_area, duration_text, image_quality, summary, used_provider, used_model, now_iso)

    # Vision AI responded cleanly
    if parsed.get("image_clarity_sufficient") is False:
        status_val = "retake_requested"
    else:
        status_val = "completed"

    urgency = str(parsed.get("urgency_level") or "routine").lower()
    if urgency not in ("routine", "prompt", "emergency"):
        urgency = "prompt" if (symptoms.get("fever") or symptoms.get("spreading")) else "routine"

    summary = {
        "status": status_val,
        "urgency_level": urgency,
        "urgency_explanation": parsed.get("urgency_explanation") or "",
        "clarity_feedback": parsed.get("clarity_feedback") or "",
        "visible_findings": parsed.get("visible_findings") or {},
        "possible_conditions": parsed.get("possible_conditions") or [],
        "alternative_explanations": parsed.get("alternative_explanations") or [],
        "warning_signs": parsed.get("warning_signs") or [],
        "recommended_next_steps": parsed.get("recommended_next_steps") or [],
        "doctor_followup_questions": parsed.get("doctor_followup_questions") or [],
        "confidence_note": parsed.get("confidence_note") or (
            "Preliminary AI visual observations carry significant uncertainty; a photograph alone cannot confirm a dermatological diagnosis."
        ),
        "disclaimer": SKIN_DISCLAIMER,
    }
    _save_skin_record(
        assessment_id, user_id, patient_id, body_area, duration_text, symptoms,
        allergies_text, medications_text, False, [], image_paths, image_quality,
        used_provider, used_model, status_val, urgency, summary, now_iso
    )
    return _format_skin_response(assessment_id, body_area, duration_text, image_quality, summary, used_provider, used_model, now_iso)


def _save_skin_record(
    assessment_id: str,
    user_id: str,
    patient_id: Optional[str],
    body_area: str,
    duration_text: str,
    symptoms: Dict[str, Any],
    allergies_text: str,
    medications_text: str,
    emergency_flagged: bool,
    emergency_reasons: List[str],
    image_paths: List[str],
    image_quality: List[Dict[str, Any]],
    vision_provider: str,
    vision_model: str,
    status_val: str,
    urgency: str,
    summary: Dict[str, Any],
    created_at: str,
) -> None:
    con = get_db_connection()
    con.execute(
        """
        INSERT INTO skin_assessments (
            id, user_id, patient_id, body_area, duration_text, symptoms_json,
            allergies_text, medications_text, emergency_flagged, emergency_reasons_json,
            image_paths_json, image_quality_json, vision_provider, vision_model,
            status, urgency_level, ai_summary_json, shared_with_doctor, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (
            assessment_id, user_id, patient_id, body_area, duration_text, json.dumps(symptoms),
            sanitize_ai_text(allergies_text), sanitize_ai_text(medications_text),
            1 if emergency_flagged else 0, json.dumps(emergency_reasons),
            json.dumps(image_paths), json.dumps(image_quality), vision_provider, vision_model,
            status_val, urgency, json.dumps(summary), created_at,
        ),
    )
    con.commit()


def _format_skin_response(
    assessment_id: str,
    body_area: str,
    duration_text: str,
    image_quality: List[Dict[str, Any]],
    summary: Dict[str, Any],
    provider: str,
    model: str,
    created_at: str,
) -> Dict[str, Any]:
    return {
        "id": assessment_id,
        "body_area": body_area,
        "duration_text": duration_text,
        "vision_provider": provider,
        "vision_model": model,
        "images": image_quality,
        **summary,
        "created_at": created_at,
    }
