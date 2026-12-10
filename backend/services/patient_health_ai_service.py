"""
AYUSHBridge Personal Patient Health AI Service:
- Structured 6-part patient health assistant (`what_reported`, `what_it_may_indicate`,
  `possible_explanations`, `warning_signs`, `next_steps`, `when_to_see_doctor`)
- Interactive Smart Symptom Checker with Front/Back Body Map context
- Multilingual support (English, Hindi, Telugu, Tamil, Kannada, Malayalam)
- Educational Medication Information lookup (never prescribes or alters treatment)
- Doctor-Ready Consultation Summary compiler (requires patient review/approval)
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from backend.config import settings
from backend.data.healthcare_db import ensure_runtime_schema, get_db_connection
from backend.services.assistant_store import sanitize_ai_text
from backend.services.local_slm_service import run_local_slm_pipeline
from backend.services.web_enrichment_service import fetch_web_enrichment

logger = logging.getLogger("ayushbridge.patient_health_ai")

SUPPORTED_LANGUAGES = {
    "en": "English",
    "hi": "हिन्दी (Hindi)",
    "te": "తెలుగు (Telugu)",
    "ta": "தமிழ் (Tamil)",
    "kn": "ಕನ್ನಡ (Kannada)",
    "ml": "മലയാളം (Malayalam)",
}

_LANG_SECTION_LABELS: Dict[str, Dict[str, str]] = {
    "hi": {
        "intro": "सरल भाषा में स्वास्थ्य मार्गदर्शन (शैक्षिक जानकारी, चिकित्सक का विकल्प नहीं):",
        "reported": "आपने जो लक्षण/विवरण बताया",
        "indicate": "यह जानकारी क्या संकेत दे सकती है",
        "possible": "संभावित कारण / व्याख्या",
        "warning": "चेतावनी के संकेत (तुरंत डॉक्टर को दिखाएँ)",
        "next": "सुझाए गए अगले कदम",
        "doctor": "डॉक्टर से कब परामर्श करें",
        "emergency_prefix": "आपातकालीन सहायता: तुरंत 112 पर कॉल करें या नजदीकी अस्पताल जाएँ।",
    },
    "te": {
        "intro": "సరళమైన ఆరోగ్య మార్గదర్శకం (విద్యాపరమైన సమాచారం మాత్రమే):",
        "reported": "మీరు తెలిపిన వివరాలు",
        "indicate": "ఈ సమాచారం ఏమి సూచించవచ్చు",
        "possible": "సంభావ్య కారణాలు",
        "warning": "హెచ్చరిక సంకేతాలు",
        "next": "తదుపరి సూచనలు",
        "doctor": "వైద్యుడిని ఎప్పుడు సంప్రదించాలి",
        "emergency_prefix": "అత్యవసర సహాయం కోసం వెంటనే 112 కు కాల్ చేయండి.",
    },
    "ta": {
        "intro": "எளிய சுகாதார வழிகாட்டல் (கல்வித் தகவல் மட்டுமே):",
        "reported": "நீங்கள் தெரிவித்த விவரங்கள்",
        "indicate": "இது எதைக் குறிக்கலாம்",
        "possible": "சாத்தியமான காரணங்கள்",
        "warning": "அபாய அறிகுறிகள்",
        "next": "அடுத்த படிகள்",
        "doctor": "மருத்துவரை எப்போது அணுக வேண்டும்",
        "emergency_prefix": "அவசர உதவிக்கு உடனே 112 எண்ணை அழைக்கவும்.",
    },
    "kn": {
        "intro": "ಸರಳ ಆರೋಗ್ಯ ಮಾರ್ಗದರ್ಶನ (ಶೈಕ್ಷಣಿಕ ಮಾಹಿತಿ ಮಾತ್ರ):",
        "reported": "ನೀವು ತಿಳಿಸಿದ ವಿವರಗಳು",
        "indicate": "ಇದು ಏನನ್ನು ಸೂಚಿಸಬಹುದು",
        "possible": "ಸಂಭಾವ್ಯ ಕಾರಣಗಳು",
        "warning": "ಎಚ್ಚರಿಕೆಯ ಚಿಹ್ನೆಗಳು",
        "next": "ಮುಂದಿನ ಹಂತಗಳು",
        "doctor": "ವೈದ್ಯರನ್ನು ಯಾವಾಗ ಸಂಪರ್ಕಿಸಬೇಕು",
        "emergency_prefix": "ತುರ್ತು ಸಹಾಯಕ್ಕಾಗಿ ತಕ್ಷಣ 112 ಗೆ ಕರೆ ಮಾಡಿ.",
    },
    "ml": {
        "intro": "ലളിതമായ ആരോഗ്യ മാർഗ്ഗനിർദ്ദേശം (വിദ്യാഭ്യാസ വിവരം മാത്രം):",
        "reported": "നിങ്ങൾ അറിയിച്ച വിവരങ്ങൾ",
        "indicate": "ഇത് എന്താണ് സൂചിപ്പിക്കുന്നത്",
        "possible": "സാധ്യതയുള്ള കാരണങ്ങൾ",
        "warning": "മുന്നറിയിപ്പ് ലക്ഷണങ്ങൾ",
        "next": "അടുത്ത നടപടികൾ",
        "doctor": "എപ്പോൾ ഡോക്ടറെ കാണണം",
        "emergency_prefix": "അടിയന്തര സഹായത്തിന് ഉടൻ 112 വിളിക്കുക.",
    },
}

BODY_MAP_REGIONS = [
    {"id": "head", "label": "Head", "views": ["front", "back"]},
    {"id": "eyes", "label": "Eyes", "views": ["front"]},
    {"id": "ears", "label": "Ears", "views": ["front", "back"]},
    {"id": "nose", "label": "Nose", "views": ["front"]},
    {"id": "mouth", "label": "Mouth & Throat", "views": ["front"]},
    {"id": "neck", "label": "Neck", "views": ["front", "back"]},
    {"id": "chest", "label": "Chest", "views": ["front"]},
    {"id": "abdomen", "label": "Abdomen", "views": ["front"]},
    {"id": "back", "label": "Upper & Lower Back", "views": ["back"]},
    {"id": "arms", "label": "Arms & Shoulders", "views": ["front", "back"]},
    {"id": "hands", "label": "Hands & Wrists", "views": ["front", "back"]},
    {"id": "legs", "label": "Legs & Knees", "views": ["front", "back"]},
    {"id": "feet", "label": "Feet & Ankles", "views": ["front", "back"]},
    {"id": "skin", "label": "Skin (General)", "views": ["front", "back"]},
]

_SYMPTOM_EMERGENCY_KEYWORDS = (
    ("chest pain", "Chest pain or pressure"),
    ("difficulty breathing", "Difficulty breathing or shortness of breath"),
    ("shortness of breath", "Difficulty breathing or shortness of breath"),
    ("can't breathe", "Difficulty breathing"),
    ("tongue swelling", "Swelling of tongue or throat"),
    ("throat swelling", "Swelling of tongue or throat"),
    ("unconscious", "Loss of consciousness or fainting"),
    ("fainting", "Fainting / sudden dizziness"),
    ("slurred speech", "Sudden weakness, numbness, or slurred speech"),
    ("one side weakness", "Sudden one-sided body weakness"),
    ("severe bleeding", "Heavy uncontrolled bleeding"),
)

COMMON_SYMPTOM_CATALOG = [
    "Headache", "Fever", "Cough", "Sore Throat", "Fatigue", "Joint Pain",
    "Skin Rash", "Itching", "Stomach Pain", "Nausea", "Acidity / Heartburn",
    "Dizziness", "Shortness of Breath", "Body Ache", "Back Pain", "Insomnia",
    "Swelling", "Loss of Appetite",
]


def detect_emergency_in_text(text: str, associated: Optional[List[str]] = None) -> Tuple[bool, List[str]]:
    combined = f"{text or ''} {' '.join(associated or [])}".lower()
    found: List[str] = []
    for kw, label in _SYMPTOM_EMERGENCY_KEYWORDS:
        if kw in combined and label not in found:
            found.append(label)
    return bool(found), found


def _get_patient_personal_context(user_id: str) -> Dict[str, Any]:
    con = get_db_connection()
    pat = con.execute("SELECT id, name, age, gender FROM patients WHERE owner_user_id = ? LIMIT 1", (user_id,)).fetchone()
    meds = con.execute(
        "SELECT medication_name, dosage, frequency FROM patient_medications WHERE user_id = ? AND is_active = 1 LIMIT 8",
        (user_id,),
    ).fetchall()
    allergies = con.execute(
        "SELECT allergen, severity FROM patient_allergies WHERE user_id = ? LIMIT 8",
        (user_id,),
    ).fetchall()
    consents = dict(
        con.execute("SELECT consent_type, granted FROM patient_consents WHERE user_id = ?", (user_id,)).fetchall()
    )
    return {
        "patient_id": pat[0] if pat else None,
        "patient_name": pat[1] if pat else None,
        "age": pat[2] if pat else None,
        "gender": pat[3] if pat else None,
        "active_medications": [{"name": m[0], "dosage": m[1], "frequency": m[2]} for m in meds],
        "allergies": [{"allergen": a[0], "severity": a[1]} for a in allergies],
        "consents": consents,
    }


async def generate_structured_health_reply(
    *,
    user_id: str,
    tenant_id: str,
    role: str,
    question: str,
    language: str = "en",
    document_ids: Optional[List[str]] = None,
    body_regions: Optional[List[str]] = None,
    include_web_info: bool = True,
) -> Dict[str, Any]:
    """Generate a patient-friendly, 6-section grounded health response."""
    clean_q = sanitize_ai_text(question.strip())
    lang = language if language in SUPPORTED_LANGUAGES else "en"
    labels = _LANG_SECTION_LABELS.get(lang, {
        "intro": "Structured Patient Health Guidance (Educational Only — Not a Diagnosis):",
        "reported": "What You Reported",
        "indicate": "What This Information May Indicate",
        "possible": "Possible Explanations",
        "warning": "Important Warning Signs",
        "next": "Suggested Next Steps",
        "doctor": "When to Consult a Healthcare Professional",
        "emergency_prefix": f"Emergency Support: Call {settings.EMERGENCY_HELPLINE} or visit the nearest hospital immediately.",
    })

    ctx = _get_patient_personal_context(user_id)
    has_consent_ai = bool(ctx["consents"].get("ai_processing", 1))
    is_emerg, emerg_reasons = detect_emergency_in_text(clean_q, body_regions)

    if is_emerg:
        sections = {
            "what_reported": clean_q,
            "what_it_may_indicate": "Your message mentions symptoms that can signal a medical emergency.",
            "possible_explanations": ["Immediate clinical evaluation is safer than waiting for automated guidance."],
            "warning_signs": emerg_reasons,
            "next_steps": [
                labels["emergency_prefix"],
                "Stay seated or lie down safely and ask someone nearby to stay with you.",
            ],
            "when_to_see_doctor": "Right now — seek emergency care immediately.",
        }
        answer_md = (
            f"### 🚨 Urgent Safety Guidance\n\n{labels['emergency_prefix']}\n\n"
            f"- **Flagged Warning Signs:** {', '.join(emerg_reasons)}\n"
            f"- **Action:** Please contact **{settings.EMERGENCY_HELPLINE}** (India National Emergency) or go to the nearest emergency room immediately."
        )
        return {
            "answer": answer_md,
            "structured": sections,
            "emergency_flagged": True,
            "emergency_reasons": emerg_reasons,
            "language": lang,
            "suggested_codes": [],
            "web_sources": [],
            "analyzed_documents": [],
            "grounding_source": "AYUSHBridge Emergency Triage Gate",
        }

    # Check if information is very short / needs follow-up clarification
    words = [w for w in re.findall(r"[A-Za-z0-9\u0900-\u0D7F]+", clean_q) if len(w) > 1]
    needs_followup = len(words) <= 3 and not document_ids

    slm_res = await run_local_slm_pipeline(
        raw_query=clean_q,
        user_id=user_id,
        tenant_id=tenant_id,
        role=role,
        patient_id=ctx["patient_id"] if has_consent_ai else None,
        document_ids=document_ids,
        include_web_info=include_web_info,
    )

    suggested = slm_res.get("suggested") or []
    web_sources = slm_res.get("web_sources") or []
    docs = slm_res.get("analyzed_documents") or []

    reported_parts = [clean_q]
    if body_regions:
        reported_parts.append(f"Selected Body Area(s): {', '.join(body_regions)}")
    if ctx["active_medications"] and has_consent_ai:
        reported_parts.append("Recorded Medications: " + ", ".join(m["name"] for m in ctx["active_medications"][:4]))
    if ctx["allergies"] and has_consent_ai:
        reported_parts.append("Recorded Allergies: " + ", ".join(a["allergen"] for a in ctx["allergies"][:4]))
    if docs:
        reported_parts.append("Uploaded File(s): " + ", ".join(d["filename"] for d in docs))

    possible_exps: List[str] = []
    for c in suggested[:3]:
        bio_part = f" (Biomedical cross-reference: {c['biomedical']})" if c.get("biomedical") and c["biomedical"] != "None" else ""
        possible_exps.append(
            f"**{c['namaste_display']}** ({c['system']} terminology `{c['namaste_code']}`, ICD-11 TM2 `{c['tm2_code']}`){bio_part}"
        )
    for ws in web_sources[:2]:
        possible_exps.append(f"**{ws['title']}** *({ws['source']})*: {ws['summary'][:220]}")
    if not possible_exps:
        possible_exps.append(
            "Multiple everyday, nutritional, infectious, or stress-related factors can cause similar symptoms; more details help narrow educational information."
        )

    followup_qs = [
        "How long has this been happening (hours, days, or weeks)?",
        "How severe is it right now (mild, moderate, or interfering with daily sleep/activity)?",
        "Do you also have fever, shortness of breath, rash, dizziness, or recent new medications?",
    ]

    indicate_text = (
        "Your question relates to symptoms or health records that benefit from structured clinical evaluation rather than guesswork."
        if not suggested
        else f"Your description matches educational concepts in AYUSHBridge's terminology database including {suggested[0]['namaste_display']} ({suggested[0]['system']})."
    )
    if needs_followup:
        indicate_text += " Brief queries leave out important context — answering the follow-up questions below helps clarify next steps."

    warning_signs = [
        f"Seek immediate emergency care (call {settings.EMERGENCY_HELPLINE}) for chest pain, trouble breathing, tongue/throat swelling, confusion, or fainting.",
        "Seek prompt medical review if symptoms rapidly worsen, fever rises persistently, or you cannot keep fluids down.",
    ]
    next_steps = [
        "Note when your symptoms started, what makes them better or worse, and any medications or allergies.",
        "Upload any recent lab reports or prescriptions in Medical Reports so values can be explained clearly.",
        *( [f"Helpful questions to consider: {q}" for q in followup_qs] if needs_followup else ["Consider sharing a Patient-Approved Summary with your doctor via Appointments."] ),
    ]
    when_doctor = (
        "Consult a qualified doctor or AYUSH practitioner if symptoms persist beyond a few days, interfere with normal activities, "
        "involve children/elderly/pregnant individuals, or carry any warning signs."
    )

    sections = {
        "what_reported": " | ".join(reported_parts),
        "what_it_may_indicate": indicate_text,
        "possible_explanations": possible_exps,
        "warning_signs": warning_signs,
        "next_steps": next_steps,
        "when_to_see_doctor": when_doctor,
    }

    md_lines = [
        f"### {labels['intro']}",
        f"**1. {labels['reported']}**\n- " + "\n- ".join(reported_parts),
        f"**2. {labels['indicate']}**\n{indicate_text}",
        f"**3. {labels['possible']}**\n- " + "\n- ".join(possible_exps),
        f"**4. {labels['warning']}**\n- " + "\n- ".join(warning_signs),
        f"**5. {labels['next']}**\n- " + "\n- ".join(next_steps),
        f"**6. {labels['doctor']}**\n{when_doctor}",
    ]
    if web_sources:
        md_lines.append(
            "**Sources & Limitations:** External summaries come from public medical/encyclopedic references and local database concepts. They do not confirm a diagnosis."
        )

    return {
        "answer": "\n\n".join(md_lines),
        "structured": sections,
        "followup_questions": followup_qs,
        "emergency_flagged": False,
        "emergency_reasons": [],
        "language": lang,
        "suggested_codes": suggested[:4],
        "web_sources": web_sources,
        "analyzed_documents": docs,
        "grounding_source": f"Patient Health Assistant ({SUPPORTED_LANGUAGES.get(lang, 'English')}) + {slm_res.get('grounding', 'Local DB')}",
    }


async def assess_patient_symptoms(
    *,
    user_id: str,
    patient_id: Optional[str],
    body_regions: List[str],
    symptoms: List[str],
    duration_text: str,
    severity: str,
    frequency: str,
    associated_symptoms: List[str],
    history_text: str,
    medications_text: str,
    allergies_text: str,
    free_text: str = "",
    language: str = "en",
) -> Dict[str, Any]:
    """Run Symptom Checker + Body Map assessment, emergency gate, DB persistence & urgency guidance."""
    ensure_runtime_schema()
    asmt_id = f"sym-asmt-{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    helpline = settings.EMERGENCY_HELPLINE or "112"

    all_sym_text = " ".join(symptoms + associated_symptoms + [free_text, severity])
    is_emerg, emerg_reasons = detect_emergency_in_text(all_sym_text, associated_symptoms)

    if is_emerg:
        urgency = "emergency"
    elif (severity or "").lower() == "severe" or "fever" in all_sym_text.lower() and "spread" in all_sym_text.lower():
        urgency = "prompt"
    else:
        urgency = "routine"

    web_sources: List[Dict[str, str]] = []
    if not is_emerg and symptoms:
        web_sources = await fetch_web_enrichment(" ".join(symptoms[:2]), enabled=True)

    explanations: List[str] = []
    if body_regions:
        explanations.append(f"Selected anatomical area(s): {', '.join(body_regions)}.")
    for ws in web_sources[:2]:
        explanations.append(f"{ws['title']} ({ws['source']}): {ws['summary'][:220]}")
    if not explanations:
        explanations.append("Symptoms depend on onset, vitals, and physical exam findings.")

    doctor_questions = [
        f"What could be causing {', '.join(symptoms[:3]) or 'my symptoms'} affecting {', '.join(body_regions) or 'this area'} over {duration_text or 'this timeframe'}?",
        "What examination or laboratory checks would help confirm the cause safely?",
        "What warning symptoms should prompt an urgent return visit?",
    ]

    assessment_payload = {
        "status": "emergency" if is_emerg else "completed",
        "urgency_level": urgency,
        "emergency_flagged": is_emerg,
        "emergency_reasons": emerg_reasons,
        "emergency_guidance": (
            f"Call {helpline} or go to the nearest emergency hospital immediately." if is_emerg else ""
        ),
        "what_reported": {
            "body_regions": body_regions,
            "symptoms": symptoms,
            "duration": duration_text,
            "severity": severity,
            "frequency": frequency,
            "associated_symptoms": associated_symptoms,
        },
        "possible_explanations": explanations,
        "warning_signs": emerg_reasons or [
            f"Call {helpline} for chest pain, trouble breathing, throat/tongue swelling, confusion, or severe sudden pain.",
        ],
        "recommended_next_steps": (
            [f"Seek emergency care immediately via {helpline}."] if is_emerg
            else [
                "Monitor symptoms and record temperature/BP if applicable under My Health.",
                "Discuss this educational summary with a doctor if symptoms worsen or do not improve.",
            ]
        ),
        "doctor_questions": doctor_questions,
        "web_sources": web_sources,
        "disclaimer": "Educational preliminary symptom guidance only. Does not diagnose disease or replace a qualified doctor.",
    }

    con = get_db_connection()
    con.execute(
        """
        INSERT INTO symptom_assessments (
            id, user_id, patient_id, body_regions_json, symptoms_json, duration_text,
            severity, frequency, associated_symptoms_json, history_text, medications_text,
            allergies_text, emergency_flagged, urgency_level, ai_assessment_json, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            asmt_id, user_id, patient_id, json.dumps(body_regions), json.dumps(symptoms),
            sanitize_ai_text(duration_text), severity, frequency, json.dumps(associated_symptoms),
            sanitize_ai_text(history_text), sanitize_ai_text(medications_text), sanitize_ai_text(allergies_text),
            1 if is_emerg else 0, urgency, json.dumps(assessment_payload), now_iso,
        ),
    )
    con.commit()

    return {"id": asmt_id, "created_at": now_iso, "language": language, **assessment_payload}


async def lookup_medication_education(medication_name: str) -> Dict[str, Any]:
    """Return educational medication summary from public reference sources without prescribing."""
    clean_name = sanitize_ai_text((medication_name or "").strip())
    if not clean_name:
        return {"medication": "", "summary": "Enter a medication name to view educational information."}
    sources = await fetch_web_enrichment(f"{clean_name} medication", enabled=True)
    return {
        "medication": clean_name,
        "educational_summary": (
            sources[0]["summary"] if sources
            else "Educational summary unavailable offline. Consult an official formulary or your doctor/pharmacist."
        ),
        "sources": sources,
        "safety_note": "Educational information only. Never start, stop, or adjust dosage without consulting your prescribing clinician.",
    }


def compile_doctor_ready_summary(
    *,
    user_id: str,
    patient_id: Optional[str],
    doctor_id: Optional[str] = None,
    approve_for_sharing: bool = False,
) -> Dict[str, Any]:
    """Assemble concise doctor-ready consultation summary from patient-entered & AI items."""
    ensure_runtime_schema()
    con = get_db_connection()

    sym_rows = con.execute(
        "SELECT id, body_regions_json, symptoms_json, duration_text, urgency_level, created_at FROM symptom_assessments WHERE user_id = ? ORDER BY created_at DESC LIMIT 3",
        (user_id,),
    ).fetchall()
    skin_rows = con.execute(
        "SELECT id, body_area, duration_text, urgency_level, ai_summary_json, created_at FROM skin_assessments WHERE user_id = ? ORDER BY created_at DESC LIMIT 3",
        (user_id,),
    ).fetchall()
    doc_rows = con.execute(
        "SELECT id, filename, extraction_method, extracted_preview, created_at FROM patient_documents WHERE uploaded_by = ? OR patient_id = ? ORDER BY created_at DESC LIMIT 5",
        (user_id, patient_id or ""),
    ).fetchall()
    meds = con.execute(
        "SELECT medication_name, dosage, frequency FROM patient_medications WHERE user_id = ? AND is_active = 1",
        (user_id,),
    ).fetchall()
    allergies = con.execute(
        "SELECT allergen, severity FROM patient_allergies WHERE user_id = ?",
        (user_id,),
    ).fetchall()

    all_symptoms: List[str] = []
    durations: List[str] = []
    ai_observations: List[str] = []
    warnings: List[str] = []
    questions: List[str] = []

    for r in sym_rows:
        try:
            all_symptoms.extend(json.loads(r[2] or "[]"))
        except Exception:
            pass
        if r[3]:
            durations.append(r[3])
        ai_observations.append(f"Symptom Check ({r[5][:10]}): urgency={r[4]}, regions={r[1]}")

    for r in skin_rows:
        if r[2]:
            durations.append(r[2])
        try:
            sj = json.loads(r[4] or "{}")
        except Exception:
            sj = {}
        ai_observations.append(f"Skin Assessment ({r[1]}, {r[5][:10]}): status={sj.get('status')}, urgency={r[3]}")
        warnings.extend(sj.get("warning_signs") or [])
        questions.extend(sj.get("doctor_followup_questions") or [])

    summary_obj = {
        "patient_reported_symptoms": list(dict.fromkeys(all_symptoms)),
        "symptom_durations": list(dict.fromkeys(durations)),
        "active_medications": [{"name": m[0], "dosage": m[1], "frequency": m[2]} for m in meds],
        "allergies": [{"allergen": a[0], "severity": a[1]} for a in allergies],
        "uploaded_documents": [{"id": d[0], "filename": d[1], "method": d[2], "preview": d[3]} for d in doc_rows],
        "ai_preliminary_observations": ai_observations,
        "important_warning_signs": list(dict.fromkeys(warnings))[:5],
        "questions_for_doctor": list(dict.fromkeys(questions))[:6] or [
            "What is the most likely clinical explanation for these findings?",
            "Which confirmatory tests or next steps do you recommend?",
        ],
        "provenance_notice": "Patient-reported & AI preliminary observations only — requires clinician verification.",
    }

    sum_id = f"docsum-{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    con.execute(
        """
        INSERT INTO doctor_summaries (id, user_id, patient_id, doctor_id, title, summary_json, patient_approved, shared_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            sum_id,
            user_id,
            patient_id,
            doctor_id,
            f"Doctor-Ready Health Summary ({now_iso[:10]})",
            json.dumps(summary_obj),
            1 if approve_for_sharing else 0,
            now_iso if approve_for_sharing else None,
            now_iso,
        ),
    )
    con.commit()

    return {
        "id": sum_id,
        "patient_approved": approve_for_sharing,
        "shared_with_doctor_id": doctor_id if approve_for_sharing else None,
        "summary": summary_obj,
        "created_at": now_iso,
    }
