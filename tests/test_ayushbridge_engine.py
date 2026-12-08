import pytest
from app.config import settings
from app.models.terminology import DualCodeRequest
from app.services.terminology_engine import terminology_engine
from app.services.dual_coding_service import dual_coding_service


def test_database_loaded():
    assert len(terminology_engine.records) >= 1400
    ayurveda_count = sum(1 for r in terminology_engine.records if r.system_type == "Ayurveda")
    siddha_count = sum(1 for r in terminology_engine.records if r.system_type == "Siddha")
    unani_count = sum(1 for r in terminology_engine.records if r.system_type == "Unani")

    assert ayurveda_count >= 700
    assert siddha_count >= 150
    assert unani_count >= 350


def test_colleague_mapping_aaa1():
    # AAA-1: vAtasa~jcayaH -> SR11 (Accumulation of Vata pattern)
    rec = terminology_engine.get_by_namaste_code("AAA-1")
    assert rec is not None
    assert rec.icd11_tm2_code == "SR11"
    assert "Accumulation of Vata" in rec.icd11_tm2_display
    assert rec.system_type == "Ayurveda"
    assert rec.mapping_type == "colleague_curated"


def test_colleague_mapping_aab1():
    # AAB-1: atipralApaH -> SQ00 (Delirium disorder)
    rec = terminology_engine.get_by_namaste_code("AAB-1")
    assert rec is not None
    assert rec.icd11_tm2_code == "SQ00"
    assert "Delirium" in rec.icd11_tm2_display


def test_unani_mapping():
    # A-2.1: Shaqīqa Ḥārra -> SK01 (Migraine disorder TM2)
    matches = terminology_engine.search("Shaqīqa", limit=5)
    assert len(matches) > 0
    top = matches[0]
    assert top.record.system_type == "Unani"
    assert "SK01" in [m.record.icd11_tm2_code for m in matches] or "SD10" in [m.record.icd11_tm2_code for m in matches]


def test_siddha_mapping():
    # BD: Kāḷañcakappaṭai -> SN4A (Psoriasis disorder TM2)
    matches = terminology_engine.search("Kāḷañcakappaṭai", limit=5)
    assert len(matches) > 0
    top = matches[0]
    assert top.record.system_type == "Siddha"
    assert top.record.icd11_tm2_code == "SN4A"
    assert top.record.icd11_bio_code == "EA90"  # Psoriasis biomedical


def test_native_script_search():
    # Search with Devanagari script
    matches = terminology_engine.search("वातसञ्चयः", limit=1)
    assert len(matches) > 0
    assert matches[0].record.namaste_code == "AAA-1"
    assert matches[0].match_strategy == "native_script"


def test_fhir_translate_operation():
    # Translate AAA-1
    res = dual_coding_service.translate_concept(code="AAA-1")
    assert res.resourceType == "Parameters"
    
    # Verify result=true
    result_param = next(p for p in res.parameter if p.name == "result")
    assert result_param.valueBoolean is True

    # Verify concept match
    match_param = next(p for p in res.parameter if p.name == "match")
    concept_part = next(part for part in match_param.part if part.name == "concept")
    assert concept_part.valueCoding.code == "SR11"
    assert concept_part.valueCoding.system == settings.ICD11_TM2_SYSTEM_URI


def test_dual_coded_condition_generation():
    req = DualCodeRequest(
        term="AAA-1",
        patient_id="Patient/demo-patient-001",
        clinical_status="active",
        verification_status="confirmed",
        include_biomedical=True
    )
    cond = dual_coding_service.generate_dual_coded_condition(req)
    assert cond.resourceType == "Condition"
    assert cond.subject.reference == "Patient/demo-patient-001"
    
    # Check codings
    codings = cond.code.coding
    assert len(codings) >= 2
    namaste_coding = next(c for c in codings if c.system == settings.NAMASTE_SYSTEM_URI)
    assert namaste_coding.code == "AAA-1"
    tm2_coding = next(c for c in codings if c.system == settings.ICD11_TM2_SYSTEM_URI)
    assert tm2_coding.code == "SR11"


def test_export_concept_map():
    cmap = dual_coding_service.export_concept_map()
    assert cmap.resourceType == "ConceptMap"
    assert cmap.status == "active"
    assert len(cmap.group[0].element) >= 1400


if __name__ == "__main__":
    test_database_loaded()
    test_colleague_mapping_aaa1()
    test_colleague_mapping_aab1()
    test_unani_mapping()
    test_siddha_mapping()
    test_native_script_search()
    test_fhir_translate_operation()
    test_dual_coded_condition_generation()
    test_export_concept_map()
    print("ALL 9 CORE AYUSHBRIDGE VERIFICATION TESTS PASSED SUCCESSFULLY!")
