from typing import Optional
from fastapi import APIRouter, Depends, Query, Request
from backend.models.fhir import Parameters, ConceptMap
from backend.services.dual_coding_service import dual_coding_service
from backend.services.security import get_current_user

router = APIRouter(
    tags=["FHIR R4 Terminology Operations"],
    dependencies=[Depends(get_current_user)],
)


@router.get(
    "/ConceptMap/$translate",
    response_model=Parameters,
    summary="FHIR R4 ConceptMap $translate Operation",
    description="Standard FHIR R4 Terminology Service endpoint translating a code from NAMASTE to ICD-11 TM2 (or vice versa)."
)
async def translate_concept_get(
    code: str = Query(..., description="The code that is to be translated (e.g. AAA-1, AYU-MOR-0452)"),
    system: Optional[str] = Query(None, description="The system for the code that is to be translated"),
    targetsystem: Optional[str] = Query(None, description="The target code system (e.g. http://id.who.int/icd/release/11/mms)"),
    url: Optional[str] = Query(None, description="A canonical URL for a concept map")
) -> Parameters:
    clean_system = system if isinstance(system, str) else None
    clean_target = targetsystem if isinstance(targetsystem, str) else None
    return dual_coding_service.translate_concept(code=code, system=clean_system, target_system=clean_target)


@router.post(
    "/ConceptMap/$translate",
    response_model=Parameters,
    summary="FHIR R4 ConceptMap $translate (POST body)",
    description="Accepts FHIR Parameters resource in POST body to perform concept translation."
)
async def translate_concept_post(request: Request) -> Parameters:
    body = await request.json()
    code = ""
    system = None
    target_system = None

    # Handle standard FHIR Parameters body or simple JSON
    if "parameter" in body:
        for p in body.get("parameter", []):
            if p.get("name") == "code":
                code = p.get("valueCode") or p.get("valueString") or ""
            elif p.get("name") == "system":
                system = p.get("valueUri") or p.get("valueString")
            elif p.get("name") == "targetsystem":
                target_system = p.get("valueUri") or p.get("valueString")
    else:
        code = body.get("code", "")
        system = body.get("system")
        target_system = body.get("targetsystem")

    return dual_coding_service.translate_concept(code=code, system=system, target_system=target_system)


@router.get(
    "/ConceptMap/namaste-to-icd11tm2",
    response_model=ConceptMap,
    summary="Retrieve NAMASTE to ICD-11 TM2 ConceptMap Resource",
    description="Returns the full HL7 FHIR R4 ConceptMap specification aligning Indian AYUSH morbidity codes with WHO ICD-11 TM2."
)
async def get_concept_map() -> ConceptMap:
    return dual_coding_service.export_concept_map()
