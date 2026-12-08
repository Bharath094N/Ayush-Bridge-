from collections import defaultdict
import uuid
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

from backend.config import settings
from backend.models.fhir import (
    Condition, CodeableConcept, Coding, Reference, Extension, Meta,
    Parameters, Parameter, ParameterPart, ConceptMap, ConceptMapGroup, ConceptMapElement, ConceptMapTarget
)
from backend.models.terminology import TerminologyRecord, DualCodeRequest
from backend.services.terminology_engine import terminology_engine

_FHIR_EQUIVALENCE_MAP = {
    "relatedto": "relatedto",
    "related": "relatedto",
    "equivalent": "equivalent",
    "equal": "equal",
    "wider": "wider",
    "broader": "wider",
    "subsumes": "subsumes",
    "narrower": "narrower",
    "specializes": "specializes",
    "inexact": "inexact",
    "unmatched": "unmatched",
    "unmapped": "unmatched",
    "disjoint": "disjoint",
}


def normalize_fhir_equivalence(val: Optional[str]) -> str:
    """Normalize internal mapping equivalence to HL7 FHIR R4 concept-map-equivalence codes."""
    clean = (val or "equivalent").strip().lower()
    return _FHIR_EQUIVALENCE_MAP.get(clean, "relatedto")


class DualCodingService:
    def __init__(self):
        self.engine = terminology_engine

    def translate_concept(
        self,
        code: str,
        system: Optional[str] = None,
        target_system: Optional[str] = None
    ) -> Parameters:
        """
        Implements FHIR R4 ConceptMap/$translate operation:
        Takes code + system and translates to target_system, returning a FHIR Parameters resource.
        """
        record: Optional[TerminologyRecord] = None
        source_is_namaste = True

        # Identify input system
        if system and "namaste" in system.lower():
            record = self.engine.get_by_namaste_code(code)
            source_is_namaste = True
        elif system and "icd" in system.lower():
            record = self.engine.get_by_icd11_tm2_code(code)
            source_is_namaste = False
        else:
            # Auto-detect code system
            record = self.engine.get_by_namaste_code(code)
            if not record:
                record = self.engine.get_by_icd11_tm2_code(code)
                source_is_namaste = False

        if not record:
            return Parameters(
                parameter=[
                    Parameter(name="result", valueBoolean=False),
                    Parameter(name="message", valueString=f"Concept code '{code}' not found in terminology repository.")
                ]
            )

        if source_is_namaste:
            wants_bio = bool(target_system and any(k in target_system.lower() for k in ("bio", "biomed", "mms-bio")) and record.icd11_bio_code)
            if wants_bio:
                target_coding = Coding(
                    system=settings.ICD11_BIO_SYSTEM_URI,
                    code=record.icd11_bio_code,
                    display=record.icd11_bio_display
                )
            else:
                target_coding = Coding(
                    system=settings.ICD11_TM2_SYSTEM_URI,
                    code=record.icd11_tm2_code,
                    display=record.icd11_tm2_display
                )
        else:
            target_coding = Coding(
                system=settings.NAMASTE_SYSTEM_URI,
                code=record.namaste_code,
                display=record.namaste_display
            )

        match_parts = [
            ParameterPart(name="equivalence", valueCode=normalize_fhir_equivalence(record.equivalence)),
            ParameterPart(name="concept", valueCoding=target_coding),
            ParameterPart(
                name="comment",
                valueString=f"Provenance: {record.provenance} ({record.mapping_status}). Definition: {record.ayush_definition[:120]}..."
            )
        ]

        # Include biomedical equivalent if available
        if record.icd11_bio_code:
            match_parts.append(
                ParameterPart(
                    name="biomedicalEquivalent",
                    valueCoding=Coding(
                        system=settings.ICD11_BIO_SYSTEM_URI,
                        code=record.icd11_bio_code,
                        display=record.icd11_bio_display
                    )
                )
            )

        return Parameters(
            parameter=[
                Parameter(name="result", valueBoolean=True),
                Parameter(name="message", valueString=f"Successful mapping found for {code}"),
                Parameter(
                    name="match",
                    part=match_parts
                )
            ]
        )

    def generate_dual_coded_condition(self, req: DualCodeRequest) -> Condition:
        """
        Creates a valid FHIR R4 Condition resource dual-coded with NAMASTE and ICD-11 TM2.
        """
        # Find best matching terminology record
        matches = self.engine.search(req.term, limit=1)
        if not matches:
            # Fallback when no match is found: create unmapped Condition with user text
            condition_id = f"cond-{uuid.uuid4().hex[:8]}"
            return Condition(
                id=condition_id,
                meta=Meta(profile=[settings.NRCES_CONDITION_PROFILE]),
                clinicalStatus=CodeableConcept(
                    coding=[Coding(system="http://terminology.hl7.org/CodeSystem/condition-clinical", code=req.clinical_status)]
                ),
                verificationStatus=CodeableConcept(
                    coding=[Coding(system="http://terminology.hl7.org/CodeSystem/condition-ver-status", code=req.verification_status)]
                ),
                category=[
                    CodeableConcept(
                        coding=[Coding(system="http://terminology.hl7.org/CodeSystem/condition-category", code="encounter-diagnosis", display="Encounter Diagnosis")]
                    )
                ],
                code=CodeableConcept(text=req.term),
                subject=Reference(reference=req.patient_id),
                recordedDate=datetime.now(timezone.utc).isoformat()
            )

        top_match = matches[0]
        rec = top_match.record

        # Construct Codings: NAMASTE Primary + (if mapped) ICD-11 TM2 + ICD-11 Bio
        codings: List[Coding] = [
            Coding(
                system=settings.NAMASTE_SYSTEM_URI,
                code=rec.namaste_code,
                display=rec.namaste_display,
                userSelected=True,
                extension=[
                    Extension(url="http://ayushbridge.org/fhir/system-type", valueString=rec.system_type),
                    Extension(url="http://ayushbridge.org/fhir/mapping-status", valueString=rec.mapping_status),
                    Extension(url="http://ayushbridge.org/fhir/provenance", valueString=rec.provenance),
                ],
            )
        ]

        if rec.is_mapped and rec.icd11_tm2_code and rec.icd11_tm2_code != "UNMAPPED":
            codings.append(
                Coding(
                    system=settings.ICD11_TM2_SYSTEM_URI,
                    code=rec.icd11_tm2_code,
                    display=rec.icd11_tm2_display,
                    extension=[
                        Extension(url="http://ayushbridge.org/fhir/mapping-confidence", valueDecimal=top_match.score),
                        Extension(url="http://ayushbridge.org/fhir/mapping-equivalence", valueCode=rec.equivalence),
                        Extension(url="http://ayushbridge.org/fhir/match-strategy", valueString=top_match.match_strategy),
                        Extension(url="http://ayushbridge.org/fhir/confidence-tier", valueString=top_match.confidence_tier),
                    ],
                )
            )

        # Tertiary: Biomedical ICD-11 Code (if requested and present)
        if req.include_biomedical and rec.icd11_bio_code:
            codings.append(
                Coding(
                    system=settings.ICD11_BIO_SYSTEM_URI,
                    code=rec.icd11_bio_code,
                    display=rec.icd11_bio_display,
                    extension=[
                        Extension(url="http://ayushbridge.org/fhir/mapping-type", valueString="biomedical-crosswalk")
                    ]
                )
            )

        condition_id = f"ayush-cond-{uuid.uuid4().hex[:8]}"

        return Condition(
            id=condition_id,
            meta=Meta(
                profile=[settings.NRCES_CONDITION_PROFILE],
                lastUpdated=datetime.now(timezone.utc).isoformat()
            ),
            clinicalStatus=CodeableConcept(
                coding=[
                    Coding(
                        system="http://terminology.hl7.org/CodeSystem/condition-clinical",
                        code=req.clinical_status,
                        display=req.clinical_status.capitalize()
                    )
                ]
            ),
            verificationStatus=CodeableConcept(
                coding=[
                    Coding(
                        system="http://terminology.hl7.org/CodeSystem/condition-ver-status",
                        code=req.verification_status,
                        display=req.verification_status.capitalize()
                    )
                ]
            ),
            category=[
                CodeableConcept(
                    coding=[
                        Coding(
                            system="http://terminology.hl7.org/CodeSystem/condition-category",
                            code="encounter-diagnosis",
                            display="Encounter Diagnosis"
                        )
                    ]
                )
            ],
            code=CodeableConcept(
                coding=codings,
                text=f"{rec.namaste_display} (TM2: {rec.icd11_tm2_display})"
            ),
            subject=Reference(reference=req.patient_id),
            encounter=Reference(reference=req.encounter_id) if req.encounter_id else None,
            recordedDate=datetime.now(timezone.utc).isoformat()
        )

    def export_concept_map(self) -> ConceptMap:
        """
        Exports the entire mapping repository as a valid FHIR R4 ConceptMap resource
        with FHIR R4-normalized concept-map-equivalence codes.
        """
        elements: List[ConceptMapElement] = []
        for rec in self.engine.records:
            src_code = (rec.namaste_code or "").strip()
            tgt_code = (rec.icd11_tm2_code or "").strip()
            if not src_code or not tgt_code:
                continue
            equiv = normalize_fhir_equivalence(rec.equivalence)
            if tgt_code == "UNMAPPED":
                equiv = "unmatched"
            elements.append(
                ConceptMapElement(
                    code=src_code,
                    display=rec.namaste_display,
                    target=[
                        ConceptMapTarget(
                            code=tgt_code,
                            display=rec.icd11_tm2_display,
                            equivalence=equiv,
                            comment=f"Biomedical equivalent: {rec.icd11_bio_code} ({rec.icd11_bio_display})"
                            if rec.icd11_bio_code
                            else None,
                        )
                    ],
                )
            )

        return ConceptMap(
            id="conceptmap-namaste-to-icd11tm2",
            url=settings.CONCEPT_MAP_URI,
            version="1.0.0",
            name="NAMASTE_to_ICD11_TM2_Mapping",
            title="National AYUSH Morbidity Terminologies to WHO ICD-11 TM2 ConceptMap",
            status="active",
            publisher="AYUSHBridge Capstone Project",
            description="Official FHIR R4 ConceptMap aligning Indian National AYUSH Morbidity portal codes with WHO ICD-11 Traditional Medicine Module 2.",
            sourceUri=settings.NAMASTE_SYSTEM_URI,
            targetUri=settings.ICD11_TM2_SYSTEM_URI,
            group=[
                ConceptMapGroup(
                    source=settings.NAMASTE_SYSTEM_URI,
                    target=settings.ICD11_TM2_SYSTEM_URI,
                    element=elements
                )
            ]
        )

    def validate_fhir_condition(self, resource: dict) -> dict:
        """
        Real-time HL7 FHIR R4 / NRCES ABDM Condition Conformance Validator.
        Verifies structure, required codings, system URIs, clinical/verification statuses, and dual-coding linkage.
        """
        errors: List[str] = []
        warnings: List[str] = []
        checks_passed: List[str] = []

        if not isinstance(resource, dict):
            return {
                "valid": False,
                "compliance_score": 0.0,
                "errors": ["Payload must be a JSON object representing a FHIR R4 Condition resource."],
                "warnings": [],
                "checks_passed": [],
            }

        if resource.get("resourceType") == "Condition":
            checks_passed.append("resourceType == Condition")
        else:
            errors.append(f"resourceType must be 'Condition', found '{resource.get('resourceType')}'.")

        profiles = ((resource.get("meta") or {}).get("profile")) or []
        if settings.NRCES_CONDITION_PROFILE in profiles:
            checks_passed.append("ABDM NRCES Condition profile present")
        else:
            warnings.append(f"Missing recommended ABDM profile '{settings.NRCES_CONDITION_PROFILE}' in meta.profile.")

        subj = (resource.get("subject") or {}).get("reference") or ""
        if subj.startswith("Patient/") and len(subj) > len("Patient/"):
            checks_passed.append("subject.reference links to FHIR Patient")
        else:
            errors.append("Missing or invalid subject.reference (expected 'Patient/<id>').")

        clin_codes = [c.get("code") for c in ((resource.get("clinicalStatus") or {}).get("coding") or []) if isinstance(c, dict)]
        if any(c in ("active", "recurrence", "relapse", "inactive", "remission", "resolved") for c in clin_codes):
            checks_passed.append("clinicalStatus valid")
        else:
            errors.append("clinicalStatus.coding must contain a valid FHIR R4 clinical status code.")

        ver_codes = [c.get("code") for c in ((resource.get("verificationStatus") or {}).get("coding") or []) if isinstance(c, dict)]
        if any(c in ("unconfirmed", "provisional", "differential", "confirmed", "refuted", "entered-in-error") for c in ver_codes):
            checks_passed.append("verificationStatus valid")
        else:
            errors.append("verificationStatus.coding must contain a valid FHIR R4 verification status code.")

        codings = (resource.get("code") or {}).get("coding") or []
        has_namaste = False
        has_tm2 = False
        has_bio = False
        for c in codings:
            if not isinstance(c, dict):
                continue
            sys_uri = (c.get("system") or "").strip()
            code_val = (c.get("code") or "").strip()
            if not sys_uri or not code_val:
                errors.append("Every code.coding entry must specify both 'system' and 'code'.")
                continue
            if sys_uri == settings.NAMASTE_SYSTEM_URI:
                has_namaste = True
            elif sys_uri == settings.ICD11_TM2_SYSTEM_URI:
                if code_val.startswith("S") or code_val.startswith("TM2"):
                    has_tm2 = True
                else:
                    has_bio = True
            elif sys_uri == settings.ICD11_BIO_SYSTEM_URI:
                has_bio = True

        if has_namaste:
            checks_passed.append("NAMASTE traditional medicine Coding present")
        else:
            warnings.append(f"No Coding with NAMASTE system URI '{settings.NAMASTE_SYSTEM_URI}'.")

        if has_tm2:
            checks_passed.append("WHO ICD-11 TM2 Coding present")
        else:
            warnings.append("Dual-coding incomplete: missing WHO ICD-11 Chapter 26 (TM2) Coding.")

        if has_bio:
            checks_passed.append("Biomedical ICD-11 MMS Coding linked")

        total_rules = 6
        passed = len(checks_passed) if len(checks_passed) <= total_rules else total_rules
        indep = self.run_independent_fhir_validation(resource)
        if not indep["independent_valid"]:
            errors.extend(indep["independent_errors"])
        else:
            checks_passed.append(f"Independent schema check passed ({indep['validator']})")

        score = round(max(0.0, (passed / total_rules) * 100.0 - (len(errors) * 15.0)), 1)
        return {
            "valid": len(errors) == 0,
            "dual_coded": has_namaste and has_tm2,
            "compliance_score": score,
            "errors": errors,
            "warnings": warnings + indep["limitations"],
            "checks_passed": checks_passed,
            "independent_validator": indep["validator"],
            "independent_valid": indep["independent_valid"],
        }

    def run_independent_fhir_validation(self, resource: Dict[str, Any]) -> Dict[str, Any]:
        """Validate FHIR JSON structure & cardinalities using `fhir.resources.R4B`."""
        limitations = [
            "Local schema validation via fhir.resources.R4B checks base HL7 structural types, required fields, and cardinalities; external NRCES India StructureDefinition profile & Terminology Server binding validation requires an HL7 FHIR IG Validator."
        ]
        if not isinstance(resource, dict):
            return {
                "validator": "fhir.resources.R4B",
                "independent_valid": False,
                "independent_errors": ["Resource must be a JSON object."],
                "limitations": limitations,
            }
        rtype = resource.get("resourceType")
        try:
            from fhir.resources.R4B.bundle import Bundle as R4BBundle
            from fhir.resources.R4B.composition import Composition as R4BComposition
            from fhir.resources.R4B.conceptmap import ConceptMap as R4BConceptMap
            from fhir.resources.R4B.condition import Condition as R4BCondition
            from fhir.resources.R4B.parameters import Parameters as R4BParameters
            from fhir.resources.R4B.patient import Patient as R4BPatient

            model_map = {
                "Condition": R4BCondition,
                "Patient": R4BPatient,
                "Bundle": R4BBundle,
                "Parameters": R4BParameters,
                "ConceptMap": R4BConceptMap,
                "Composition": R4BComposition,
            }
            cls = model_map.get(rtype)
            if cls is None:
                return {
                    "validator": "fhir.resources.R4B (8.4.0)",
                    "independent_valid": False,
                    "independent_errors": [f"Unsupported resourceType '{rtype}' for local validation."],
                    "limitations": limitations,
                }
            cls.model_validate(resource)
            return {
                "validator": "fhir.resources.R4B (8.4.0)",
                "independent_valid": True,
                "independent_errors": [],
                "limitations": limitations,
            }
        except Exception as exc:
            return {
                "validator": "fhir.resources.R4B (8.4.0)",
                "independent_valid": False,
                "independent_errors": [f"FHIR R4B schema validation error: {str(exc)[:350]}"],
                "limitations": limitations,
            }


dual_coding_service = DualCodingService()
