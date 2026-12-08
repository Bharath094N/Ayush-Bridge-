import pytest
from app.routers.auth import list_users, login, LoginRequest
from app.routers.patients import list_patients, get_patient_detail, create_consultation, export_patient_bundle, NewConsultationRequest
from app.routers.verifications import list_verifications, review_item, submit_candidate, ReviewDecisionRequest, SubmitCandidateRequest
from app.routers.analytics import get_dashboard_metrics, list_audit_logs, export_mappings_csv
from app.routers.ai_lab import run_benchmark_evaluation
from app.routers.ai_assistant import assistant_query, AssistantQuery


def sync_run(coro):
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value


def test_auth_users_and_login():
    from fastapi import HTTPException

    users = sync_run(list_users())
    assert len(users) >= 5
    roles = [u.role for u in users]
    assert "admin" in roles
    assert "doctor" in roles
    assert "ayush_practitioner" in roles
    assert "terminology_expert" in roles
    assert "researcher" in roles

    # Passwordless role-only login must be rejected
    with pytest.raises(HTTPException) as exc:
        sync_run(login(LoginRequest(role="doctor")))
    assert exc.value.status_code == 401

    # Valid credential login as doctor
    res = sync_run(login(LoginRequest(username_or_email="r.mehta@apollo.org", password="ayushbridge2026")))
    assert res.user.role == "doctor"
    assert "Dr." in res.user.full_name


def test_patient_management_and_consultation():
    patients = sync_run(list_patients())
    assert len(patients) >= 5

    # Get patient detail for pt-101 (has seeded consultations)
    detail = sync_run(get_patient_detail("pt-101"))
    assert detail.patient.id == "pt-101"
    assert len(detail.consultations) >= 1

    # Record new consultation
    req = NewConsultationRequest(
        term="AAA-2",
        clinical_status="active",
        verification_status="confirmed",
        notes="Aggravation of Vata with generalized roughness."
    )
    cns = sync_run(create_consultation("pt-101", req))
    assert cns.patient_id == "pt-101"
    assert cns.namaste_code == "AAA-2"
    assert cns.icd11_tm2_code == "SR12"


def test_export_patient_bundle():
    bundle = sync_run(export_patient_bundle("pt-101"))
    assert bundle["resourceType"] == "Bundle"
    assert bundle["type"] == "document"
    assert bundle["total"] >= 3

    resource_types = [e["resource"]["resourceType"] for e in bundle["entry"]]
    assert "Patient" in resource_types
    assert "Organization" in resource_types
    assert "Condition" in resource_types
    assert "Provenance" in resource_types


def test_human_in_the_loop_verifications():
    # Submit a candidate mapping so a pending item is always available for review
    candidate_req = SubmitCandidateRequest(
        system_type="Ayurveda",
        source_code="AAA-NEW-99",
        source_display="navavata vikara",
        target_code="SR10",
        target_display="Vitiation of vata pattern (TM2)",
        comments="Newly encountered clinical syndrome"
    )
    new_sub = sync_run(submit_candidate(candidate_req))
    assert new_sub.status == "pending"
    assert new_sub.source_code == "AAA-NEW-99"

    # List items and review the pending candidate
    items = sync_run(list_verifications(status="all"))
    assert len(items) >= 5

    pending = [i for i in items if i.status == "pending"]
    assert len(pending) > 0
    target_item = pending[0]

    review_req = ReviewDecisionRequest(
        decision="approved",
        reviewer_id="usr-003",
        reviewer_name="Prof. K. Swaminathan",
        reviewer_role="terminology_expert",
        comments="Clinically and lexically validated against authoritative WHO TM2 references."
    )
    updated = sync_run(review_item(target_item.id, review_req))
    assert updated.status == "approved"
    assert updated.reviewer_name == "Prof. K. Swaminathan"


def test_analytics_and_audit():
    dash = sync_run(get_dashboard_metrics())
    kpis = dash["kpis"]
    assert kpis["total_terminology_records"] >= 7000
    assert kpis["total_mappings_generated"] >= 1400
    assert "systems_breakdown" in dash

    # Audit logs
    logs = sync_run(list_audit_logs(limit=10))
    assert len(logs) >= 5

    # CSV export
    csv_res = sync_run(export_mappings_csv())
    assert "Source_System" in csv_res.body.decode()


def test_ai_evaluation_lab():
    eval_res = sync_run(run_benchmark_evaluation())
    assert "evaluation_summary" in eval_res
    assert "algorithms_comparison" in eval_res
    algos = eval_res["algorithms_comparison"]
    assert len(algos) == 4

    # Verify Hybrid AI outperforms exact baseline
    exact = next(a for a in algos if "Exact" in a["algorithm"])
    hybrid = next(a for a in algos if "Hybrid" in a["algorithm"])
    assert hybrid["top_1_accuracy"] > exact["top_1_accuracy"]
    assert hybrid["f1_score"] > exact["f1_score"]


def test_ai_assistant():
    res = sync_run(assistant_query(AssistantQuery(message="What is the TM2 code for Shaqiqa?")))
    assert "Shaqīqa" in res.answer or "SK01" in res.answer or len(res.suggested_codes) > 0
    assert len(res.references) >= 2


if __name__ == "__main__":
    test_auth_users_and_login()
    test_patient_management_and_consultation()
    test_export_patient_bundle()
    test_human_in_the_loop_verifications()
    test_analytics_and_audit()
    test_ai_evaluation_lab()
    test_ai_assistant()
    print("ALL HEALTHCARE PLATFORM TESTS PASSED SUCCESSFULLY!")
