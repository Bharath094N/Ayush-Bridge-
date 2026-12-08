"""
Tests for AYUSHBridge Local SLM, Supplemental Internet Enrichment, and Patient PDF/Image OCR Reader.
"""

import io
import json

import pymupdf
from PIL import Image, ImageDraw
from fastapi.testclient import TestClient

from backend.main import app
from backend.services.security import create_jwt_token
from backend.services.web_enrichment_service import build_safe_web_search_terms

client = TestClient(app)


def _headers(user_id: str, username: str, role: str, tenant_id: str = "ten-aiia"):
    token = create_jwt_token({
        "sub": user_id,
        "username": username,
        "role": role,
        "tenant_id": tenant_id,
    })
    return {"Authorization": f"Bearer {token}"}


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text, fontsize=14)
    out = doc.tobytes()
    doc.close()
    return out


def _make_clinical_image_bytes(lines) -> bytes:
    img = Image.new("RGB", (640, 200), "white")
    draw = ImageDraw.Draw(img)
    y = 30
    for line in lines:
        draw.text((28, y), line, fill="black")
        y += 42
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_local_slm_replaces_gemini_even_when_key_set(monkeypatch):
    """AI Assistant must run on Local SLM + SQLite DB instead of external Gemini API."""
    from backend.services import gemini_service

    def _forbid_gemini(*args, **kwargs):
        raise AssertionError("Gemini API must not be invoked by AI Assistant!")

    monkeypatch.setenv("GEMINI_API_KEY", "should-never-be-called")
    monkeypatch.setattr(gemini_service, "generate_grounded_gemini_result", _forbid_gemini)
    monkeypatch.setattr(gemini_service, "stream_grounded_gemini_response", _forbid_gemini)

    headers = _headers("usr-001", "dr.sharma", "ayush_practitioner", "ten-aiia")
    info = client.get("/api/v1/ai-assistant/model-info", headers=headers)
    assert info.status_code == 200
    assert info.json()["engine"] == "local_slm"
    assert info.json()["gemini_enabled"] is False

    res = client.post(
        "/api/v1/ai-assistant/query",
        json={"message": "Explain Amavata", "include_web_info": False},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert "Local SLM" in data["grounding_source"]
    assert "Gemini" not in data["grounding_source"]
    assert len(data["suggested_codes"]) >= 1
    client.delete(f"/api/v1/ai-assistant/history/{data['session_id']}", headers=headers)


def test_web_enrichment_pii_scrubbing_and_citation(monkeypatch):
    """Verify web query strips patient PII and cites supplemental internet sources."""
    safe_terms = build_safe_web_search_terms(
        "Explain Migraine for patient 91-4829-1049-5501 email test@clinic.org phone +91-9845012345",
        [{"biomedical": "8A80 (Migraine)", "tm2_display": "Migraine disorder"}],
    )
    assert safe_terms
    joined = " ".join(safe_terms)
    assert "91-4829-1049-5501" not in joined
    assert "test@clinic.org" not in joined
    assert "9845012345" not in joined

    async def _fake_web_fetch(question, retrieved_concepts=None, enabled=True):
        return [
            {
                "title": "Migraine",
                "source": "Wikipedia Medical/Reference",
                "summary": "Migraine is a primary headache disorder characterized by recurrent moderate-to-severe headaches.",
                "url": "https://en.wikipedia.org/wiki/Migraine",
            }
        ]

    from backend.services import web_enrichment_service
    monkeypatch.setattr(web_enrichment_service, "fetch_web_enrichment", _fake_web_fetch)

    headers = _headers("usr-001", "dr.sharma", "ayush_practitioner", "ten-aiia")
    res = client.post(
        "/api/v1/ai-assistant/query",
        json={"message": "What is the TM2 code for Shaqiqa?", "include_web_info": True},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert "Supplemental Information from Internet" in data["answer"]
    assert len(data["web_sources"]) == 1
    assert data["web_sources"][0]["title"] == "Migraine"
    client.delete(f"/api/v1/ai-assistant/history/{data['session_id']}", headers=headers)


def test_patient_pdf_upload_tenant_isolation_and_slm_reading():
    """Verify patient PDF upload, text extraction, tenant isolation, and Local SLM reading."""
    aiia_headers = _headers("usr-001", "dr.sharma", "ayush_practitioner", "ten-aiia")
    apollo_headers = _headers("usr-002", "dr.mehta", "doctor", "ten-apollo")

    pdf_bytes = _make_pdf_bytes(
        "AYUSH Clinical Summary\nChief Complaint: Joint pain and Shaqiqa migraine headache.\nCode Ref: A-2\nBP: 124/80 mmHg"
    )
    up = client.post(
        "/api/v1/patients/pt-101/documents",
        files={"file": ("patient_report.pdf", pdf_bytes, "application/pdf")},
        headers=aiia_headers,
    )
    assert up.status_code == 200, up.text
    doc = up.json()["document"]
    doc_id = doc["id"]
    assert doc["extraction_method"] == "pymupdf_text"
    assert "Shaqiqa" in doc["extracted_text"]
    assert len(doc["detected_codes"]) >= 1

    # Tenant isolation: another clinic cannot access pt-101 documents
    assert client.get("/api/v1/patients/pt-101/documents", headers=apollo_headers).status_code == 403
    assert client.get(f"/api/v1/patients/pt-101/documents/{doc_id}", headers=apollo_headers).status_code == 403

    # Detail & binary download work for authorized tenant
    det = client.get(f"/api/v1/patients/pt-101/documents/{doc_id}", headers=aiia_headers)
    assert det.status_code == 200
    assert "Joint pain" in det.json()["document"]["extracted_text"]

    raw_dl = client.get(f"/api/v1/patients/pt-101/documents/{doc_id}/file", headers=aiia_headers)
    assert raw_dl.status_code == 200
    assert raw_dl.content.startswith(b"%PDF-")

    # Local SLM reads patient PDF automatically when patient_id & document_ids are passed
    ai_res = client.post(
        "/api/v1/ai-assistant/query",
        json={
            "message": "Read the uploaded patient report and explain the findings",
            "patient_id": "pt-101",
            "document_ids": [doc_id],
            "include_web_info": False,
        },
        headers=aiia_headers,
    )
    assert ai_res.status_code == 200, ai_res.text
    ai_data = ai_res.json()
    assert "patient_report.pdf" in ai_data["answer"]
    assert "BP: 124/80" in ai_data["answer"] or "Joint pain" in ai_data["answer"]
    assert len(ai_data["analyzed_documents"]) == 1
    assert ai_data["analyzed_documents"][0]["id"] == doc_id

    client.delete(f"/api/v1/ai-assistant/history/{ai_data['session_id']}", headers=aiia_headers)
    del_res = client.delete(f"/api/v1/patients/pt-101/documents/{doc_id}", headers=aiia_headers)
    assert del_res.status_code == 200


def test_ai_assistant_image_ocr_upload_and_stream():
    """Verify clinical image upload OCR extraction and SSE streaming analysis."""
    headers = _headers("usr-001", "dr.sharma", "ayush_practitioner", "ten-aiia")
    img_bytes = _make_clinical_image_bytes([
        "CLINICAL NOTE",
        "AMAVATA JOINT SWELLING",
        "SHAQIQA MIGRAINE",
    ])

    up = client.post(
        "/api/v1/ai-assistant/upload-document",
        files={"file": ("scan_note.png", img_bytes, "image/png")},
        headers=headers,
    )
    assert up.status_code == 200, up.text
    doc = up.json()["document"]
    doc_id = doc["id"]
    assert doc["extraction_method"] == "rapidocr_image"
    extracted_upper = (doc["extracted_text"] or "").upper()
    assert "AMAVATA" in extracted_upper or "SHAQIQA" in extracted_upper

    stream_res = client.post(
        "/api/v1/ai-assistant/stream",
        json={
            "message": "Read this uploaded image report and map the terms.",
            "document_ids": [doc_id],
            "include_web_info": False,
        },
        headers=headers,
    )
    assert stream_res.status_code == 200
    events = [
        json.loads(line[5:].strip())
        for line in stream_res.text.splitlines()
        if line.startswith("data:")
    ]
    done = next(e for e in events if e.get("type") == "done")
    assert "scan_note.png" in done["answer"]
    assert len(done["analyzed_documents"]) == 1

    client.delete(f"/api/v1/ai-assistant/history/{done['session_id']}", headers=headers)
    del_res = client.delete(f"/api/v1/ai-assistant/documents/{doc_id}", headers=headers)
    assert del_res.status_code == 200
