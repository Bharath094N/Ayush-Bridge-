from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Body, Depends, HTTPException
from backend.models.fhir import Condition
from backend.models.terminology import DualCodeRequest
from backend.services.dual_coding_service import dual_coding_service
from backend.services.security import get_current_user, get_optional_current_user, log_user_activity

MAX_BATCH_CONDITIONS = 50

router = APIRouter(
    prefix="/condition",
    tags=["FHIR Condition & Dual-Coding"],
    dependencies=[Depends(get_current_user)],
)


@router.post(
    "/dual-code",
    response_model=Condition,
    summary="Generate Dual-Coded FHIR R4 Condition",
    description="Accepts diagnostic clinical term (e.g. 'Amavata', 'joint stiffness and ama') and generates a dual-coded FHIR R4 Condition with both NAMASTE and ICD-11 TM2 codes."
)
async def generate_dual_code(
    req: DualCodeRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
) -> Condition:
    cond = dual_coding_service.generate_dual_coded_condition(req)
    user_id = current_user["id"] if isinstance(current_user, dict) else "anonymous"
    log_user_activity(user_id, "dual_coding", f"Generated dual-coding for '{req.term}' (FHIR Condition {cond.id})")
    log_user_activity(user_id, "fhir_generation", f"Generated FHIR R4 Condition {cond.id}")
    return cond


@router.post(
    "/batch",
    response_model=List[Condition],
    summary="Batch Process Multiple Clinical Diagnoses",
    description="Processes an array of diagnosis strings/codes (max 50 items) from an encounter or discharge note, returning dual-coded FHIR Condition resources."
)
async def batch_generate_conditions(
    requests: List[DualCodeRequest],
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
) -> List[Condition]:
    if len(requests) > MAX_BATCH_CONDITIONS:
        raise HTTPException(
            status_code=422,
            detail=f"Batch limit exceeded: maximum {MAX_BATCH_CONDITIONS} clinical conditions per request.",
        )
    results = [dual_coding_service.generate_dual_coded_condition(req) for req in requests]
    user_id = current_user["id"] if isinstance(current_user, dict) else "anonymous"
    log_user_activity(user_id, "dual_coding_batch", f"Batch processed {len(results)} dual-coded FHIR Conditions")
    return results


@router.post(
    "/validate",
    summary="Real-Time FHIR R4 Condition Conformance Validator",
    description="Validates a HL7 FHIR R4 / NRCES ABDM Condition JSON payload for schema completeness and NAMASTE + ICD-11 TM2 dual-coding compliance."
)
async def validate_condition_resource(
    payload: Dict[str, Any] = Body(...),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    resource = payload.get("resource") if isinstance(payload, dict) and "resource" in payload and isinstance(payload["resource"], dict) else payload
    report = dual_coding_service.validate_fhir_condition(resource)
    user_id = current_user["id"] if isinstance(current_user, dict) else "anonymous"
    log_user_activity(user_id, "fhir_validation", f"Validated FHIR Condition (valid={report['valid']}, score={report['compliance_score']}%)")
    return report
