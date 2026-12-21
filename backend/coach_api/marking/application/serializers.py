"""Marking queue payloads."""

from coach_api.caseload.domain.status import normalize_program_status
from coach_api.caseload.infrastructure.profiles import fetch_owner_name
from coach_api.marking.domain.rules import MARKING_OVERDUE_DAYS
from coach_api.shared.domain.dates import format_date_value
from coach_api.shared.domain.dates import format_iso_date_value
from coach_api.shared.domain.values import build_initials
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import to_int
from curriculum_api.catalogue.domain.values import parse_json_value
from django.http import JsonResponse
from django.utils import timezone


def serialize_marking_row(row: dict, caseload_learner: dict | None) -> dict:
    pending_evidence = to_int(row["count_evidence_pending"])
    elapsed_days = to_int(row["elapsed_days"])
    normalized_status = normalize_program_status(row["status"])
    learner_id = row["learner_id"] or (caseload_learner or {}).get("id") or normalize_email(row["learner_email"])

    return {
        "id": str(learner_id),
        "learnerId": str(learner_id),
        "learner": row["full_name"] or (caseload_learner or {}).get("name") or "Unknown learner",
        "initials": build_initials(row["full_name"] or (caseload_learner or {}).get("name")),
        "email": row["learner_email"] or (caseload_learner or {}).get("email"),
        "programme": (caseload_learner or {}).get("cohortName") or "--",
        "group": (caseload_learner or {}).get("group") or "--",
        "status": row["status"] or "--",
        "enrollmentStatus": normalized_status,
        "isOnBreak": normalized_status == "break",
        "pendingEvidence": pending_evidence,
        "acceptedEvidence": to_int(row["evidence_accepted"]),
        "referredEvidence": to_int(row["evidence_referred"]),
        "referredClosure": to_int(row["referred_closure"]),
        "totalEvidence": to_int(row["total_evidence"]),
        "elapsedDays": elapsed_days,
        "isOverdue": elapsed_days > MARKING_OVERDUE_DAYS,
        "lastSubmission": format_date_value(row["last_sub_date"]),
        "lastSubmissionIso": format_iso_date_value(row["last_sub_date"]),
        "startDate": format_date_value(row["start_date"]),
        "module": None,
        "title": None,
        "type": None,
        "due": None,
        "words": None,
    }


def serialize_marking_submission(row, *, now=None):
    from learner_api.assignment_attempts import submission_attempts
    from learner_api.reflection_ksbs import review_summary
    now = now or timezone.now()
    submitted_at = row["submitted_at"]
    elapsed_days = max((now - submitted_at).days, 0) if submitted_at else 0
    status = "pending" if row["status"] == "submitted_for_tutor_review" else row["status"]
    ksb_review = review_summary(parse_json_value(row.get('full_submission'), {}))
    if ksb_review and ksb_review['status'] == 'pending':
        status = 'ksb_review'
    learner_name = row["learner_name"] or f"Learner {row['learner_id']}"
    initials = "".join(part[:1].upper() for part in learner_name.split()[:2]) or "L"
    return {
        "id": str(row["id"]),
        "learnerKind": row["learner_kind"],
        "learnerId": row["learner_id"],
        "learner": learner_name,
        "initials": initials,
        "programme": row["programme_name"],
        "activityType": row["activity_type"],
        "activityId": row["activity_id"],
        "activityTitle": row["activity_title"],
        "module": row["module_title"],
        "week": row["week_title"],
        "plannedOtjh": row["planned_otjh"],
        "status": status,
        "learningReflection": row["learning_reflection"],
        "ksbCodes": parse_json_value(row["ksb_codes"], []),
        **({'ksbReview': ksb_review} if ksb_review else {}),
        "ksbWeights": parse_json_value(row["ksb_weights"], {}),
        "ksbExplanations": parse_json_value(row["ksb_explanations"], {}),
        "confidenceBefore": parse_json_value(row["confidence_before"], {}),
        "confidenceAfter": parse_json_value(row["confidence_after"], {}),
        "applicationType": row["application_type"],
        "applicationText": row["application_text"],
        "evidenceFiles": parse_json_value(row["evidence_files"], []),
        "evidenceConsentConfirmed": bool(row["evidence_consent_confirmed"]),
        "selectedBenefits": parse_json_value(row["selected_benefits"], []),
        "benefitExplanation": row["benefit_explanation"],
        "actualTimeHours": row["actual_time_hours"],
        "completedDuringPaidHours": row["completed_during_paid_hours"],
        "dateCompleted": row["date_completed"].isoformat() if row["date_completed"] else None,
        "otjhConfirmed": bool(row["otjh_confirmed"]),
        "signedDeclaration": bool(row["signed_declaration"]),
        "qualityScore": row["quality_score"],
        "coachFeedback": row["coach_feedback"],
        "reviewedBy": row["reviewed_by"],
        "reviewedAt": row["reviewed_at"].isoformat() if row["reviewed_at"] else None,
        "submittedAt": submitted_at.isoformat() if submitted_at else None,
        "submittedDisplay": submitted_at.strftime("%d/%m/%Y %H:%M") if submitted_at else "--",
        "elapsedDays": elapsed_days,
        "isOverdue": status == "pending" and elapsed_days >= MARKING_OVERDUE_DAYS,
        "submissionAttempts": submission_attempts(row.get("full_submission"), row["status"], submitted_at, row["coach_feedback"], row["reviewed_by"], row["reviewed_at"]) if row["activity_type"] in ("assignment", "extra_activity") else [],
    }


def empty_marking_queue_response(owner_email, *, page=1, page_size=25):
    return JsonResponse({
        "owner": {"name": fetch_owner_name(owner_email), "email": owner_email},
        "summary": {
            "totalItems": 0,
            "activeLearners": 0,
            "pendingItems": 0,
            "acceptedItems": 0,
            "referredItems": 0,
            "overdueItems": 0,
            "assignmentItems": 0,
            "reflectionItems": 0,
            "oldestSubmission": "--",
            "overdueThresholdDays": MARKING_OVERDUE_DAYS,
        },
        "pagination": {
            "page": page,
            "pageSize": page_size,
            "totalItems": 0,
            "totalPages": 0,
            "hasNext": False,
            "hasPrevious": page > 1,
        },
        "items": [],
    })
