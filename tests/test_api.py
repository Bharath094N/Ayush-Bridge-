import pytest
from app.main import health_check, terminology_stats
from app.routers.search import search_terminology, get_by_code
from app.routers.fhir_terminology import translate_concept_get, get_concept_map
from app.routers.condition import generate_dual_code, batch_generate_conditions
from app.models.terminology import DualCodeRequest
from app.config import settings


def sync_eval(coro):
    """Execute non-blocking async coroutines without external loopback sockets."""
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value


def test_health_check():
    res = sync_eval(health_check())
    assert res["status"] == "healthy"
    assert res["service"] == "AYUSHBridge"
    assert res["fhir_version"] == "R4 (4.0.1)"
    assert res["loaded_concepts"] >= 1400


def test_terminology_stats():
    res = sync_eval(terminology_stats())
    assert res["total_terminologies"] >= 1400
    assert res["systems"]["Ayurveda"] >= 700
    assert res["systems"]["Siddha"] >= 150
    assert res["systems"]["Unani"] >= 350


def test_fhir_translate_colleague_aaa1():
    # Test colleague curated mapping AAA-1 -> SR11
    res = sync_eval(translate_concept_get(code="AAA-1"))
    assert res.resourceType == "Parameters"
    
    result_param = next(p for p in res.parameter if p.name == "result")
    assert result_param.valueBoolean is True

    match_param = next(p for p in res.parameter if p.name == "match")
    concept_part = next(part for part in match_param.part if part.name == "concept")
    assert concept_part.valueCoding.code == "SR11"
    assert "Accumulation of Vata" in concept_part.valueCoding.display


def test_fhir_translate_benchmark_seed():
    # Test seed mapping for Amavata (AYU-MOR-0452)
    res = sync_eval(translate_concept_get(code="AYU-MOR-0452"))
    assert res.resourceType == "Parameters"
    
    result_param = next(p for p in res.parameter if p.name == "result")
    assert result_param.valueBoolean is True

    match_param = next(p for p in res.parameter if p.name == "match")
    concept_part = next(part for part in match_param.part if part.name == "concept")
    assert concept_part.valueCoding.code == "TM2-AYU-1082"


def test_generate_dual_coded_condition_ayurveda():
    req = DualCodeRequest(
        term="AAA-1",
        patient_id="Patient/demo-ayush-patient-001",
        clinical_status="active",
        verification_status="confirmed",
        include_biomedical=True
    )
    cond = sync_eval(generate_dual_code(req))

    assert cond.resourceType == "Condition"
    assert cond.subject.reference == "Patient/demo-ayush-patient-001"
    
    codings = cond.code.coding
    systems = [c.system for c in codings]
    codes = [c.code for c in codings]

    assert settings.NAMASTE_SYSTEM_URI in systems
    assert settings.ICD11_TM2_SYSTEM_URI in systems
    assert "AAA-1" in codes
    assert "SR11" in codes


def test_generate_dual_coded_condition_unani():
    # Migraine (Shaqiqa) -> SK01 (TM2) + 8A80 (Biomedical Migraine)
    req = DualCodeRequest(
        term="Shaqīqa",
        patient_id="Patient/demo-patient-unani-002",
        clinical_status="active",
        verification_status="confirmed",
        include_biomedical=True
    )
    cond = sync_eval(generate_dual_code(req))
    codings = cond.code.coding
    codes = [c.code for c in codings]

    assert "A-2" in codes or "A-2.1" in codes
    assert any(c.startswith("SK01") or c.startswith("SD10") for c in codes)


def test_generate_dual_coded_condition_siddha():
    # Psoriasis (Kalañcakappatai) -> SN4A (TM2) + EA90 (Biomedical Psoriasis)
    req = DualCodeRequest(
        term="Kāḷañcakappaṭai",
        patient_id="Patient/demo-patient-siddha-003",
        clinical_status="active",
        verification_status="confirmed",
        include_biomedical=True
    )
    cond = sync_eval(generate_dual_code(req))
    codings = cond.code.coding
    codes = [c.code for c in codings]

    assert "BD" in codes or "BDB1.1" in codes
    assert "SN4A" in codes
    assert "EA90" in codes


def test_smart_search_transliteration():
    res = sync_eval(search_terminology(q="aamvat"))
    assert res.total_matches > 0
    top_match = res.matches[0]
    assert top_match.record.namaste_code == "AYU-MOR-0452"
    assert top_match.score >= 0.70


def test_smart_search_biomedical():
    res = sync_eval(search_terminology(q="Asthma"))
    assert res.total_matches > 0
    top_match = res.matches[0]
    assert "Tamaka Shwasa" in top_match.record.namaste_display


def test_get_by_code():
    rec = sync_eval(get_by_code(code="AAA-1"))
    assert rec.namaste_code == "AAA-1"
    assert rec.icd11_tm2_code == "SR11"


def test_export_concept_map():
    cmap = sync_eval(get_concept_map())
    assert cmap.resourceType == "ConceptMap"
    assert cmap.status == "active"
    assert len(cmap.group[0].element) >= 1400


if __name__ == "__main__":
    test_health_check()
    test_terminology_stats()
    test_fhir_translate_colleague_aaa1()
    test_fhir_translate_benchmark_seed()
    test_generate_dual_coded_condition_ayurveda()
    test_generate_dual_coded_condition_unani()
    test_generate_dual_coded_condition_siddha()
    test_smart_search_transliteration()
    test_smart_search_biomedical()
    test_get_by_code()
    test_export_concept_map()
    print("ALL API TEST CASES PASSED SUCCESSFULLY!")
