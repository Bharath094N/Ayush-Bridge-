from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class TerminologyRecord(BaseModel):
    id: str
    system_type: str = "Ayurveda"  # Ayurveda, Siddha, Unani, Yoga
    namaste_code: str
    namaste_display: str
    native_script: Optional[str] = None
    icd11_tm2_code: str
    icd11_tm2_display: str
    icd11_bio_code: Optional[str] = None
    icd11_bio_display: Optional[str] = None
    equivalence: str = "equivalent"  # equivalent, broader, narrower, relatedto
    relationship_type: str = "equivalent"
    mapping_type: Optional[str] = "primary"
    mapping_status: str = "verified"  # verified, pending_review, ai_suggested, unmapped
    provenance: str = "AYUSH-WHO-Crosswalk"
    is_mapped: bool = True
    confidence: float = 1.0
    ayush_definition: str = ""
    dosha_involvement: Optional[List[str]] = Field(default_factory=list)
    synonyms: List[str] = Field(default_factory=list)


class DualCodeRequest(BaseModel):
    term: str = Field(..., description="Diagnosis name, NAMASTE code, or clinical description")
    patient_id: str = Field(default="Patient/patient-ayush-001", description="FHIR Patient reference ID")
    encounter_id: Optional[str] = Field(default=None, description="FHIR Encounter reference ID")
    clinical_status: Literal["active", "recurrence", "relapse", "remission", "resolved"] = Field(
        default="active", description="active | recurrence | relapse | remission | resolved"
    )
    verification_status: Literal["unconfirmed", "provisional", "differential", "confirmed"] = Field(
        default="confirmed", description="unconfirmed | provisional | differential | confirmed"
    )
    include_biomedical: bool = Field(default=True, description="Whether to include biomedical ICD-11 code alongside TM2")


class SearchMatch(BaseModel):
    record: TerminologyRecord
    score: float
    match_strategy: str  # exact_code, native_script, exact_name, synonym, fts5_bm25, fuzzy_phonetic, semantic_definition
    explanation: Optional[str] = None
    confidence_tier: str = "high"  # high, medium, low, unmapped
    mapping_status: str = "verified"
    alternate_mappings: List[Dict[str, Any]] = Field(default_factory=list)


class SearchResponse(BaseModel):
    query: str
    total_matches: int
    matches: List[SearchMatch]
