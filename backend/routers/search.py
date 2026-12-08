import time
from typing import Optional, Dict, Any
from fastapi import APIRouter, Query, HTTPException, Depends
from backend.models.terminology import SearchResponse, TerminologyRecord
from backend.services.perf_monitor import perf_monitor
from backend.services.terminology_engine import terminology_engine
from backend.services.security import get_current_user, get_optional_current_user, log_user_activity

router = APIRouter(
    prefix="/terminology",
    tags=["Terminology Search & Autocomplete"],
    dependencies=[Depends(get_current_user)],
)


@router.get(
    "/search",
    response_model=SearchResponse,
    summary="Smart Search & Auto-complete",
    description="Multi-strategy search supporting exact codes, Sanskrit/Tamil/Arabic transliterations, and biomedical synonyms across 7,350+ concepts."
)
async def search_terminology(
    q: str = Query(..., description="Query term (e.g. 'AAA-1', 'Shaqīqa', 'Migraine', 'Psoriasis', 'Amavata', 'Asthma')"),
    system: Optional[str] = Query(None, description="Optional system filter: 'Ayurveda', 'Siddha', or 'Unani'"),
    limit: int = Query(5, ge=1, le=50, description="Max results to return"),
    threshold: float = Query(0.35, ge=0.0, le=1.0, description="Match score cutoff"),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
) -> SearchResponse:
    clean_system = system if isinstance(system, str) else None
    clean_limit = limit if isinstance(limit, int) else 5
    clean_thresh = threshold if isinstance(threshold, (int, float)) else 0.35

    t0 = time.perf_counter()
    cache_key = f"{q.strip().lower()}|{clean_system or ''}|{clean_limit}|{round(float(clean_thresh), 3)}"
    matches = perf_monitor.caches["search"].get(cache_key)
    if matches is None:
        matches = terminology_engine.search(query=q, limit=clean_limit, threshold=clean_thresh, system_filter=clean_system)
        perf_monitor.caches["search"].set(cache_key, matches)
    perf_monitor.record_search((time.perf_counter() - t0) * 1000.0)

    user_id = current_user["id"] if isinstance(current_user, dict) else "anonymous"
    sys_str = f" in {clean_system}" if clean_system else ""
    log_user_activity(user_id, "terminology_search", f"Searched terminology for '{q}'{sys_str}")

    return SearchResponse(
        query=q,
        total_matches=len(matches),
        matches=matches
    )


@router.get(
    "/suggestions",
    summary="Multilingual Autocomplete Suggestions",
    description="Sub-5ms prefix and FTS5 autocomplete suggestions across all 7,358 NAMASTE concepts and crosswalks."
)
async def suggest_terminologies(
    q: str = Query(..., min_length=1, description="Prefix or symptom to autocomplete"),
    system: Optional[str] = Query(None, description="Optional system filter: Ayurveda, Siddha, Unani"),
    limit: int = Query(8, ge=1, le=20),
):
    return {
        "query": q,
        "suggestions": terminology_engine.suggest(query=q, system_filter=system, limit=limit),
    }


@router.get(
    "/{code}",
    response_model=TerminologyRecord,
    summary="Get Terminology Record by Code",
    description="Retrieves full terminology details, including dosha breakdown and clinical definitions."
)
async def get_by_code(code: str) -> TerminologyRecord:
    rec = terminology_engine.get_by_namaste_code(code)
    if not rec:
        rec = terminology_engine.get_by_icd11_tm2_code(code)
    if not rec:
        rec = terminology_engine.get_unmapped_ayush_code(code)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Terminology record for code '{code}' not found.")
    return rec


@router.get(
    "/who-icd11/status",
    summary="WHO ICD-11 API v2 Configuration & Fallback Status",
)
async def who_icd11_status():
    from backend.services.who_icd11_service import get_who_status
    return get_who_status()


@router.get(
    "/who-icd11/search",
    summary="Search Official WHO ICD-11 MMS (with Offline SQLite Fallback)",
)
async def who_icd11_search(
    q: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=25),
    language: str = Query("en", min_length=2, max_length=10),
):
    from backend.services.who_icd11_service import search_who_icd11
    return await search_who_icd11(query=q, limit=limit, language=language)


@router.get(
    "/who-icd11/validate/{icd_code}",
    summary="Validate ICD-11 Code via Official WHO API v2 or Local Registry",
)
async def who_icd11_validate_code(
    icd_code: str,
    language: str = Query("en", min_length=2, max_length=10),
):
    from backend.services.who_icd11_service import validate_who_icd11_code
    return await validate_who_icd11_code(code=icd_code, language=language)
