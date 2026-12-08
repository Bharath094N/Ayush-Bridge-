from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from backend.data.healthcare_db import get_db_connection
from backend.services.perf_monitor import perf_monitor
from backend.services.security import get_current_user, get_optional_current_user, log_audit_event, require_roles
from backend.services.terminology_engine import terminology_engine

router = APIRouter(
    prefix="/verifications",
    tags=["Mapping Verification & Human-in-the-Loop Approval"],
    dependencies=[Depends(get_current_user)],
)


class VerificationItem(BaseModel):
    id: int
    mapping_id: Optional[int] = None
    system_type: str
    source_code: str
    source_display: str
    native_script: Optional[str] = None
    target_code: str
    target_display: str
    biomedical_code: Optional[str] = None
    biomedical_display: Optional[str] = None
    status: str  # pending, under_review, approved, rejected
    reviewer_id: Optional[str] = None
    reviewer_name: Optional[str] = None
    reviewer_role: Optional[str] = None
    comments: Optional[str] = None
    review_date: Optional[str] = None
    ai_confidence: float
    match_strategy: str
    explainability: Optional[str] = None


class ReviewDecisionRequest(BaseModel):
    decision: str  # approved, rejected, under_review
    reviewer_id: str = "usr-003"
    reviewer_name: str = "Prof. K. Swaminathan"
    reviewer_role: str = "terminology_expert"
    comments: str


class MappingEditRequest(BaseModel):
    target_code: str
    target_display: str
    biomedical_code: Optional[str] = None
    biomedical_display: Optional[str] = None
    equivalence: Optional[str] = "equivalent"
    comments: str = "Mapping refined via Human-in-the-Loop verification review."
    status: Optional[str] = None


class SubmitCandidateRequest(BaseModel):
    system_type: str
    source_code: str
    source_display: str
    native_script: Optional[str] = None
    target_code: str
    target_display: str
    biomedical_code: Optional[str] = None
    biomedical_display: Optional[str] = None
    comments: Optional[str] = None
    ai_confidence: float = 0.85
    match_strategy: str = "clinician_suggested"
    explainability: Optional[str] = None


def _row_to_item(r) -> VerificationItem:
    return VerificationItem(
        id=r[0],
        mapping_id=r[1],
        system_type=r[2],
        source_code=r[3],
        source_display=r[4],
        native_script=r[5],
        target_code=r[6],
        target_display=r[7],
        biomedical_code=r[8],
        biomedical_display=r[9],
        status=r[10],
        reviewer_id=r[11],
        reviewer_name=r[12],
        reviewer_role=r[13],
        comments=r[14],
        review_date=r[15],
        ai_confidence=float(r[16]),
        match_strategy=r[17],
        explainability=r[18],
    )


VALID_VERIFICATION_STATUSES = ("pending", "under_review", "approved", "rejected", "requires_revision")


def _record_verification_history(
    con,
    verification_id: int,
    source_code: str,
    prev_status: Optional[str],
    new_status: str,
    reviewer_id: Optional[str],
    reviewer_name: Optional[str],
    reviewer_role: Optional[str],
    comments: Optional[str],
) -> None:
    try:
        from backend.data.healthcare_db import ensure_runtime_schema
        ensure_runtime_schema()
        con.execute(
            """
            INSERT INTO mapping_verification_history
            (verification_id, source_code, previous_status, new_status, reviewer_id, reviewer_name, reviewer_role, comments, changed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                verification_id,
                source_code,
                prev_status,
                new_status,
                reviewer_id,
                reviewer_name,
                reviewer_role,
                comments or "",
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    except Exception:
        pass


@router.get("", response_model=List[VerificationItem], summary="List Verification Queue Items")
async def list_verifications(status: Optional[str] = Query(None, description="Filter by status: pending, under_review, approved, rejected, requires_revision")):
    con = get_db_connection()
    if status and status.lower() != "all":
        rows = con.execute("""
            SELECT id, mapping_id, system_type, source_code, source_display, native_script,
                   target_code, target_display, biomedical_code, biomedical_display,
                   status, reviewer_id, reviewer_name, reviewer_role, comments, review_date,
                   ai_confidence, match_strategy, explainability
            FROM mapping_verifications WHERE LOWER(status) = LOWER(?) ORDER BY id DESC
        """, (status,)).fetchall()
    else:
        rows = con.execute("""
            SELECT id, mapping_id, system_type, source_code, source_display, native_script,
                   target_code, target_display, biomedical_code, biomedical_display,
                   status, reviewer_id, reviewer_name, reviewer_role, comments, review_date,
                   ai_confidence, match_strategy, explainability
            FROM mapping_verifications ORDER BY id DESC
        """).fetchall()
    return [_row_to_item(r) for r in rows]


@router.post(
    "/{item_id}/review",
    response_model=VerificationItem,
    dependencies=[Depends(require_roles(["admin", "terminology_expert"]))],
    summary="Submit Expert Review Decision",
)
async def review_item(
    item_id: int,
    req: ReviewDecisionRequest,
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    if req.decision not in ("approved", "rejected", "under_review", "requires_revision"):
        raise HTTPException(status_code=400, detail="Decision must be 'approved', 'rejected', 'under_review', or 'requires_revision'.")

    reviewer_id = current_user["id"] if isinstance(current_user, dict) else req.reviewer_id
    reviewer_name = (current_user.get("full_name") or current_user["username"]) if isinstance(current_user, dict) else req.reviewer_name
    reviewer_role = current_user["role"] if isinstance(current_user, dict) else req.reviewer_role

    con = get_db_connection()
    row = con.execute("SELECT id, source_code, target_code, status FROM mapping_verifications WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Verification item #{item_id} not found.")

    prev_status = row[3]
    now_iso = datetime.now(timezone.utc).isoformat()
    con.execute("""
        UPDATE mapping_verifications
        SET status = ?, reviewer_id = ?, reviewer_name = ?, reviewer_role = ?, comments = ?, review_date = ?
        WHERE id = ?
    """, (req.decision, reviewer_id, reviewer_name, reviewer_role, req.comments, now_iso, item_id))
    _record_verification_history(
        con, item_id, row[1], prev_status, req.decision, reviewer_id, reviewer_name, reviewer_role, req.comments
    )
    con.commit()

    log_audit_event(
        user_id=reviewer_id,
        user_name=reviewer_name,
        user_role=reviewer_role,
        action=f"MAPPING_{req.decision.upper()}",
        details=f"Reviewer {reviewer_name} marked mapping {row[1]} -> {row[2]} as {req.decision}. Notes: {req.comments}",
        entity_type="MappingVerification",
        entity_id=str(item_id),
        tenant_id=current_user.get("tenant_id", "ten-community") if isinstance(current_user, dict) else "ten-community",
    )

    updated_row = con.execute("""
        SELECT id, mapping_id, system_type, source_code, source_display, native_script,
               target_code, target_display, biomedical_code, biomedical_display,
               status, reviewer_id, reviewer_name, reviewer_role, comments, review_date,
               ai_confidence, match_strategy, explainability
        FROM mapping_verifications WHERE id = ?
    """, (item_id,)).fetchone()

    terminology_engine.reload()
    perf_monitor.invalidate_cache("search", "admin_dashboard")
    return _row_to_item(updated_row)


@router.put(
    "/{item_id}/edit",
    response_model=VerificationItem,
    dependencies=[Depends(require_roles(["admin", "terminology_expert"]))],
    summary="Edit & Correct Terminology Crosswalk (HITL)",
)
async def edit_verification_mapping(
    item_id: int,
    req: MappingEditRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Allows an admin or terminology expert to edit a candidate mapping's ICD-11 TM2
    and Biomedical codes cleanly, syncing linked concept_mappings rows and reloading the engine.
    """
    con = get_db_connection()
    row = con.execute(
        "SELECT id, mapping_id, source_code, target_code, status FROM mapping_verifications WHERE id = ?",
        (item_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Verification item #{item_id} not found.")

    mapping_id, source_code, old_target, old_status = row[1], row[2], row[3], row[4]
    new_status = req.status if req.status in VALID_VERIFICATION_STATUSES else "approved"
    reviewer_id = current_user["id"]
    reviewer_name = current_user.get("full_name") or current_user["username"]
    reviewer_role = current_user["role"]
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_equiv = req.equivalence if req.equivalence in ("equivalent", "wider", "narrower", "broader", "relatedto", "unmatched") else "equivalent"

    con.execute(
        """
        UPDATE mapping_verifications
        SET target_code = ?, target_display = ?, biomedical_code = ?, biomedical_display = ?,
            status = ?, reviewer_id = ?, reviewer_name = ?, reviewer_role = ?,
            comments = ?, review_date = ?, ai_confidence = 1.0, match_strategy = 'expert_edited'
        WHERE id = ?
        """,
        (
            req.target_code.strip(),
            req.target_display.strip(),
            (req.biomedical_code or "").strip() or None,
            (req.biomedical_display or "").strip() or None,
            new_status,
            reviewer_id,
            reviewer_name,
            reviewer_role,
            req.comments.strip(),
            now_iso,
            item_id,
        ),
    )

    if mapping_id:
        con.execute(
            """
            UPDATE concept_mappings
            SET target_code = ?, target_display = ?, biomedical_code = ?, biomedical_display = ?,
                equivalence = ?, mapping_type = 'expert_curated', confidence = 1.0
            WHERE id = ?
            """,
            (
                req.target_code.strip(),
                req.target_display.strip(),
                (req.biomedical_code or "").strip() or None,
                (req.biomedical_display or "").strip() or None,
                clean_equiv,
                mapping_id,
            ),
        )

    _record_verification_history(
        con, item_id, source_code, old_status, new_status, reviewer_id, reviewer_name, reviewer_role, req.comments.strip()
    )
    con.commit()
    log_audit_event(
        user_id=reviewer_id,
        user_name=reviewer_name,
        user_role=reviewer_role,
        action="MAPPING_EDITED",
        details=f"Expert edited mapping #{item_id} ({source_code}): {old_target} -> {req.target_code.strip()} (status: {old_status} -> {new_status}). Notes: {req.comments}",
        entity_type="MappingVerification",
        entity_id=str(item_id),
        tenant_id=current_user.get("tenant_id", "ten-community"),
    )

    updated_row = con.execute("""
        SELECT id, mapping_id, system_type, source_code, source_display, native_script,
               target_code, target_display, biomedical_code, biomedical_display,
               status, reviewer_id, reviewer_name, reviewer_role, comments, review_date,
               ai_confidence, match_strategy, explainability
        FROM mapping_verifications WHERE id = ?
    """, (item_id,)).fetchone()

    terminology_engine.reload()
    perf_monitor.invalidate_cache("search", "admin_dashboard")
    return _row_to_item(updated_row)


@router.post("/submit-candidate", response_model=VerificationItem, summary="Submit Unmapped Term for Expert Review")
async def submit_candidate(req: SubmitCandidateRequest, current_user: dict = Depends(get_current_user)):
    con = get_db_connection()
    cur = con.cursor()
    cur.execute("""
        INSERT INTO mapping_verifications
        (system_type, source_code, source_display, native_script, target_code, target_display,
         biomedical_code, biomedical_display, status, comments, ai_confidence, match_strategy, explainability)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
    """, (
        req.system_type, req.source_code, req.source_display, req.native_script,
        req.target_code, req.target_display, req.biomedical_code, req.biomedical_display,
        req.comments or "Submitted for clinical terminology verification.",
        req.ai_confidence, req.match_strategy, req.explainability or "Submitted from clinical workspace."
    ))
    new_id = cur.lastrowid
    con.commit()

    row = con.execute("""
        SELECT id, mapping_id, system_type, source_code, source_display, native_script,
               target_code, target_display, biomedical_code, biomedical_display,
               status, reviewer_id, reviewer_name, reviewer_role, comments, review_date,
               ai_confidence, match_strategy, explainability
        FROM mapping_verifications WHERE id = ?
    """, (new_id,)).fetchone()

    perf_monitor.invalidate_cache("admin_dashboard")
    return _row_to_item(row)


@router.get("/{item_id}/history", summary="Get Immutable Verification Status Transition History")
async def get_verification_history(item_id: int):
    con = get_db_connection()
    rows = con.execute(
        """
        SELECT id, verification_id, source_code, previous_status, new_status,
               reviewer_id, reviewer_name, reviewer_role, comments, changed_at
        FROM mapping_verification_history
        WHERE verification_id = ?
        ORDER BY id DESC
        """,
        (item_id,),
    ).fetchall()
    return {
        "verification_id": item_id,
        "history": [
            {
                "id": r[0],
                "verification_id": r[1],
                "source_code": r[2],
                "previous_status": r[3],
                "new_status": r[4],
                "reviewer_id": r[5],
                "reviewer_name": r[6],
                "reviewer_role": r[7],
                "comments": r[8],
                "changed_at": r[9],
            }
            for r in rows
        ],
    }
