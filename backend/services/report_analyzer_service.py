"""
AYUSHBridge AI Medical Report Analyzer Service.

Upgrades existing PDF & image OCR extraction (`document_reader.py`) with:
- Structured Lab Biomarker extraction (test name, numeric value, unit)
- Strictly grounded Reference Range comparison (highlights abnormal HIGH/LOW ONLY
  when an explicit numeric reference range appears in the uploaded document; never
  invents missing ranges or interprets unreadable values)
- Explicit radiology scan limitation notice (text extraction only on X-Ray/CT/MRI/USG reports)
- Plain-language patient explanations & targeted questions for the doctor
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("ayushbridge.report_analyzer")

REPORT_CATEGORIES = {
    "cbc": ("Complete Blood Count (CBC)", ("hemoglobin", "wbc", "rbc", "platelet", "hematocrit", "mcv", "neutrophil")),
    "diabetes_glucose": ("Diabetes & Glucose Profile", ("hba1c", "fasting blood", "fbs", "ppbs", "random blood", "glucose", "blood sugar")),
    "thyroid": ("Thyroid Function Test", ("tsh", "free t3", "free t4", "thyroid", "ft3", "ft4")),
    "lipid_profile": ("Lipid Profile", ("cholesterol", "ldl", "hdl", "triglyceride", "vldl")),
    "liver_function": ("Liver Function Test (LFT)", ("sgot", "sgpt", "ast", "alt", "bilirubin", "alkaline phosphatase", "albumin")),
    "kidney_function": ("Kidney Function Test (KFT)", ("creatinine", "urea", "bun", "uric acid", "egfr")),
    "radiology_text_report": ("Medical Scan Report (Text Only)", ("x-ray", "xray", "mri", "ct scan", "ultrasound", "usg", "radiology", "impression")),
    "prescription": ("Prescription / Medication Plan", ("rx", "tab.", "tablet", "cap.", "capsule", "syrup", "bd", "od", "tds", "dosage")),
    "discharge_summary": ("Discharge Summary", ("discharge", "admitted", "hospital course", "diagnosis at discharge")),
}

_BIOMARKER_DEFS: List[Tuple[str, Tuple[str, ...], str]] = [
    ("Hemoglobin (Hb)", ("hemoglobin", "haemoglobin", "hb"), "Measures oxygen-carrying red blood cell protein."),
    ("Total WBC Count", ("total wbc", "wbc", "leucocyte", "leukocyte"), "White blood cell count associated with immune/infection response."),
    ("Platelet Count", ("platelet", "plt"), "Blood cells involved in normal clotting."),
    ("Fasting Blood Glucose (FBS)", ("fasting blood glucose", "fasting glucose", "fasting blood sugar", "fbs"), "Blood sugar level measured after overnight fasting."),
    ("Post-Prandial Glucose (PPBS)", ("ppbs", "post prandial", "post-prandial"), "Blood sugar level measured 2 hours after a meal."),
    ("HbA1c", ("hba1c", "glycated hemoglobin", "a1c"), "Average blood sugar control over roughly the past 2–3 months."),
    ("TSH", ("tsh", "thyroid stimulating hormone"), "Pituitary hormone regulating thyroid gland activity."),
    ("Total Cholesterol", ("total cholesterol",), "Combined blood cholesterol measurement."),
    ("LDL Cholesterol", ("ldl cholesterol", "ldl"), "Low-density lipoprotein cholesterol."),
    ("HDL Cholesterol", ("hdl cholesterol", "hdl"), "High-density lipoprotein cholesterol."),
    ("Triglycerides", ("triglycerides", "triglyceride"), "Circulating blood lipids stored as energy."),
    ("SGOT / AST", ("sgot", "ast"), "Enzyme monitored in liver and muscle health."),
    ("SGPT / ALT", ("sgpt", "alt"), "Liver enzyme evaluated in hepatic panel."),
    ("Total Bilirubin", ("total bilirubin", "bilirubin"), "Bile pigment processed by the liver."),
    ("Serum Creatinine", ("serum creatinine", "creatinine"), "Waste product filtered by the kidneys."),
    ("Blood Urea", ("blood urea", "urea", "bun"), "Nitrogen waste marker evaluated in kidney function."),
    ("Vitamin D (25-OH)", ("vitamin d", "25-oh"), "Vitamin D status important for bone and immune health."),
    ("Vitamin B12", ("vitamin b12", "b12"), "Essential vitamin for nerve function and red blood cell production."),
]

_LINE_VALUE_RE = re.compile(
    r"(?P<val>\d+(?:\.\d+)?)\s*(?P<unit>g/dL|mg/dL|mmol/L|uIU/mL|mIU/L|U/L|%|cells/cu\.?mm|/uL|K/uL|ng/mL|pg/mL)?",
    re.IGNORECASE,
)
_RANGE_RE = re.compile(r"(?P<low>\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(?P<high>\d+(?:\.\d+)?)", re.IGNORECASE)


def classify_medical_report(text: str) -> Tuple[str, str]:
    low = (text or "").lower()
    best_cat = "general_medical_document"
    best_label = "General Medical Document"
    best_hits = 0
    for cat, (label, keywords) in REPORT_CATEGORIES.items():
        hits = sum(1 for kw in keywords if kw in low)
        if hits > best_hits:
            best_hits = hits
            best_cat = cat
            best_label = label
    return best_cat, best_label


def extract_structured_lab_values(text: str) -> List[Dict[str, Any]]:
    """
    Parse lab test names, numeric values, units, and printed reference ranges cleanly.
    Never invents reference ranges when none are printed on the document.
    """
    if not text or not text.strip():
        return []

    findings: List[Dict[str, Any]] = []
    seen_tests = set()

    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if len(line) < 4:
            continue
        low = line.lower()

        matched_def = None
        matched_alias = ""
        for canonical_name, aliases, plain_desc in _BIOMARKER_DEFS:
            for al in aliases:
                if re.search(rf"\b{re.escape(al)}\b", low):
                    matched_def = (canonical_name, plain_desc)
                    matched_alias = al
                    break
            if matched_def:
                break

        if not matched_def:
            continue
        canonical_name, plain_desc = matched_def
        if canonical_name in seen_tests:
            continue

        # Look for value AFTER the test name token
        alias_pos = low.find(matched_alias)
        tail = line[alias_pos + len(matched_alias):]
        # Avoid interpreting range numbers as the test result
        range_match = _RANGE_RE.search(tail)
        tail_for_val = tail[:range_match.start()] if range_match else tail

        val_match = _LINE_VALUE_RE.search(tail_for_val)
        if not val_match:
            continue

        try:
            val_num = float(val_match.group("val"))
        except ValueError:
            continue

        unit = (val_match.group("unit") or "").strip()
        ref_low: Optional[float] = None
        ref_high: Optional[float] = None
        printed_range = "Not printed in uploaded report"
        flag = "range_not_printed"
        plain_note = f"{plain_desc} Measured value: {val_num:g} {unit}."

        if range_match:
            try:
                ref_low = float(range_match.group("low"))
                ref_high = float(range_match.group("high"))
                if ref_low <= ref_high:
                    printed_range = f"{ref_low:g} - {ref_high:g}"
                    if val_num < ref_low:
                        flag = "low"
                        plain_note += f" Below the report's printed reference range ({printed_range})."
                    elif val_num > ref_high:
                        flag = "high"
                        plain_note += f" Above the report's printed reference range ({printed_range})."
                    else:
                        flag = "normal"
                        plain_note += f" Within the report's printed reference range ({printed_range})."
            except ValueError:
                pass

        seen_tests.add(canonical_name)
        findings.append({
            "test_name": canonical_name,
            "value": val_num,
            "unit": unit,
            "reference_low": ref_low,
            "reference_high": ref_high,
            "printed_reference_range": printed_range,
            "status": flag,
            "explanation": plain_note.strip(),
        })

    return findings


def analyze_uploaded_medical_report(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Generate structured patient-friendly report analysis grounded strictly in extracted text."""
    text = (doc.get("extracted_text") or "").strip()
    cat, cat_label = classify_medical_report(text)
    lab_values = extract_structured_lab_values(text)
    abnormal = [v for v in lab_values if v["status"] in ("high", "low")]
    is_imaging_report = cat == "radiology_text_report"

    limitations = [
        "Isolated test values cannot establish a medical diagnosis without clinical history, physical examination, and laboratory-specific reference context.",
        "Always confirm OCR-extracted values against your original printed or laboratory portal report.",
    ]
    if is_imaging_report:
        limitations.insert(
            0,
            "Imaging Limitation: AYUSHBridge reads printed radiology report text only; it does NOT interpret raw X-Ray, CT, MRI, or ultrasound scan images.",
        )

    doctor_questions: List[str] = []
    if abnormal:
        ab_names = ", ".join(v["test_name"] for v in abnormal[:3])
        doctor_questions.append(f"What could explain my out-of-range result(s) for {ab_names}?")
        doctor_questions.append("Should any of these tests be repeated or followed up with additional workup?")
    elif lab_values:
        doctor_questions.append("How do these measurements fit together with my symptoms and health history?")
    if is_imaging_report:
        doctor_questions.append("Can you review the actual scan images alongside the radiologist's written impression?")
    if cat == "prescription":
        doctor_questions.append("Please confirm the dosage timing, expected duration, and possible side effects of these medications.")
    doctor_questions.append("Are there any lifestyle, diet, or follow-up steps recommended before my next visit?")

    if not text:
        plain_summary = (
            "No readable text was extracted from this document. If it is a faint scan or handwritten note, "
            "upload a clearer, higher-contrast photograph or original digital PDF from the laboratory."
        )
    elif is_imaging_report:
        plain_summary = (
            f"Detected a **{cat_label}**. Extracted {len(text.splitlines())} line(s) of text for your personal record. "
            "Review the radiologist's written impression directly with your treating clinician."
        )
    elif lab_values:
        plain_summary = (
            f"Detected **{cat_label}** with **{len(lab_values)}** recognized test value(s) "
            f"({len(abnormal)} outside the document's printed reference range)."
        )
    else:
        plain_summary = (
            f"Detected **{cat_label}** and extracted readable text alongside {len(doc.get('detected_codes') or [])} "
            "matched AYUSH/ICD-11 terminology alignment(s)."
        )

    return {
        "document_id": doc.get("id"),
        "filename": doc.get("filename"),
        "extraction_method": doc.get("extraction_method"),
        "report_category": cat,
        "report_category_label": cat_label,
        "is_imaging_report": is_imaging_report,
        "plain_language_summary": plain_summary,
        "extracted_values": lab_values,
        "abnormal_count": len(abnormal),
        "detected_terminologies": doc.get("detected_codes") or [],
        "limitations": limitations,
        "questions_for_doctor": doctor_questions,
        "extracted_preview": doc.get("extracted_preview") or text[:400],
    }
