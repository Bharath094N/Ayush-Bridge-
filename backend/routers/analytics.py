import sqlite3
import csv
import io
from typing import Dict, Any
from fastapi import APIRouter, Depends, Response
from backend.data.healthcare_db import DB_PATH
from backend.services.security import get_current_user, require_roles

router = APIRouter(
    prefix="/analytics",
    tags=["Healthcare Analytics & Auditing"],
    dependencies=[Depends(get_current_user)],
)


@router.get("/dashboard", summary="Retrieve Real Clinical Analytics & System Metrics")
async def get_dashboard_metrics() -> Dict[str, Any]:
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    total_codes = cur.execute("SELECT COUNT(*) FROM ayush_codes;").fetchone()[0]
    total_tm2 = cur.execute("SELECT COUNT(*) FROM icd11_tm_concepts;").fetchone()[0]
    total_mappings = cur.execute("SELECT COUNT(*) FROM concept_mappings;").fetchone()[0]

    # Systems breakdown in mappings
    ayu_maps = cur.execute("SELECT COUNT(*) FROM concept_mappings WHERE system_type = 'Ayurveda';").fetchone()[0]
    sid_maps = cur.execute("SELECT COUNT(*) FROM concept_mappings WHERE system_type = 'Siddha';").fetchone()[0]
    una_maps = cur.execute("SELECT COUNT(*) FROM concept_mappings WHERE system_type = 'Unani';").fetchone()[0]

    # Verification stats
    pending_reviews = cur.execute("SELECT COUNT(*) FROM mapping_verifications WHERE status = 'pending';").fetchone()[0]
    under_reviews = cur.execute("SELECT COUNT(*) FROM mapping_verifications WHERE status = 'under_review';").fetchone()[0]
    approved_reviews = cur.execute("SELECT COUNT(*) FROM mapping_verifications WHERE status = 'approved';").fetchone()[0]
    rejected_reviews = cur.execute("SELECT COUNT(*) FROM mapping_verifications WHERE status = 'rejected';").fetchone()[0]

    # Patient & consultation stats
    total_patients = cur.execute("SELECT COUNT(*) FROM patients;").fetchone()[0]
    total_consultations = cur.execute("SELECT COUNT(*) FROM consultations;").fetchone()[0]

    # Recent Audit Log Activity
    recent_logs = cur.execute("""
        SELECT timestamp, user_name, user_role, action, details
        FROM audit_logs ORDER BY id DESC LIMIT 6
    """).fetchall()

    con.close()

    # Exact Match Ratio vs Semantic Ratio
    exact_ratio = round((ayu_maps / max(1, total_mappings)) * 100, 1)
    semantic_ratio = round(((sid_maps + una_maps) / max(1, total_mappings)) * 100, 1)

    return {
        "kpis": {
            "total_terminology_records": total_codes,
            "total_mappings_generated": total_mappings,
            "pending_reviews": pending_reviews,
            "under_review": under_reviews,
            "verified_mappings": approved_reviews,
            "rejected_mappings": rejected_reviews,
            "total_patients": total_patients,
            "total_dual_coded_consultations": total_consultations
        },
        "systems_breakdown": {
            "Ayurveda": ayu_maps,
            "Siddha": sid_maps,
            "Unani": una_maps
        },
        "match_type_distribution": {
            "exact_primary_match": exact_ratio,
            "semantic_lexical_crosswalk": semantic_ratio
        },
        "recent_activities": [
            {
                "timestamp": r[0],
                "user_name": r[1],
                "user_role": r[2].replace("_", " ").title(),
                "action": r[3],
                "details": r[4]
            }
            for r in recent_logs
        ]
    }


@router.get(
    "/audit-logs",
    dependencies=[Depends(require_roles(["admin"]))],
    summary="List Immutable Audit Trail Logs (Admin Only)",
)
async def list_audit_logs(limit: int = 50):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT id, timestamp, user_name, user_role, action, details, entity_type, entity_id
        FROM audit_logs ORDER BY id DESC LIMIT ?
    """, (limit,)).fetchall()
    con.close()

    return [
        {
            "id": r[0],
            "timestamp": r[1],
            "user_name": r[2],
            "user_role": r[3],
            "action": r[4],
            "details": r[5],
            "entity_type": r[6],
            "entity_id": r[7]
        }
        for r in rows
    ]


@router.get("/export/csv", summary="Export Dual-Coding Mappings to CSV")
async def export_mappings_csv():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT source_system, system_type, source_code, source_display, native_script,
               target_code, target_display, biomedical_code, biomedical_display, equivalence, confidence
        FROM concept_mappings
    """).fetchall()
    con.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Source_System", "AYUSH_System", "NAMASTE_Code", "NAMASTE_Term", "Native_Script",
        "ICD11_TM2_Code", "ICD11_TM2_Title", "Biomedical_MMS_Code", "Biomedical_Title", "Equivalence", "Confidence"
    ])
    for r in rows:
        writer.writerow(r)

    csv_data = output.getvalue()
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=ayushbridge_mappings_export.csv"}
    )
