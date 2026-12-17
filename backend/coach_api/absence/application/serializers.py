"""Absence reports as the coach sees them."""

from coach_api.models import CoachAbsenceReport
from coach_api.shared.domain.values import build_initials
from coach_api.shared.domain.values import clean_text
from django.conf import settings
from learner_api.evidence_storage import resolve_read_url


def normalize_absence_report_status(value: str | None) -> str:
    status = clean_text(value).lower()
    if status in {
        CoachAbsenceReport.STATUS_PENDING,
        CoachAbsenceReport.STATUS_APPROVED,
        CoachAbsenceReport.STATUS_DECLINED,
    }:
        return status
    return CoachAbsenceReport.STATUS_PENDING


def serialize_absence_report(
    report: CoachAbsenceReport,
    learner=None,
    attendance_rate_override=None,
    previous_absences_override=None,
    alternative_session_override=...,
) -> dict:
    reported_by = clean_text(report.reported_by)
    if reported_by not in {"Learner", "Employer", "Coach"}:
        reported_by = "Learner"
    attendance_rate = attendance_rate_override
    if attendance_rate is None:
        attendance_rate = report.attendance_rate if report.attendance_rate is not None else 0
    status = normalize_absence_report_status(report.status)
    evidence_url = resolve_read_url(
        report.evidence_image_url,
        {
            settings.AZURE_QUARANTINE_CONTAINER,
            settings.AZURE_APPROVED_CONTAINER,
            settings.AZURE_REJECTED_CONTAINER,
        },
    )
    alternative_session = alternative_session_override
    if alternative_session is ... and report.recovery_method == 'alternative':
        from learner_api.alternative_recovery import alternative_target_details
        alternative_session = alternative_target_details(report.catchup_event_key)
    elif alternative_session is ...:
        alternative_session = None
    return {
        "id": str(report.id),
        "learnerId": str(report.learner_id),
        "learner": report.learner_name,
        "initials": build_initials(report.learner_name),
        "email": report.learner_email or None,
        "programme": clean_text(getattr(learner, "programme", None)) or "--",
        "cohort": clean_text(getattr(learner, "cohort", None)) or "--",
        "sessionTitle": report.session_title,
        "sessionDate": report.session_date.isoformat(),
        "sessionTime": report.session_time.strftime("%H:%M") if report.session_time else "--",
        "module": report.session_title,
        "tutor": report.owner_name or "--",
        "reasonCategory": report.reason_category,
        "reason": report.reason,
        "reportedBy": reported_by,
        "reportedDate": report.created_at.date().isoformat(),
        "status": status,
        "evidenceProvided": report.evidence_provided,
        "evidenceKind": report.evidence_kind,
        "evidenceType": "Image" if report.evidence_kind == "image" else "Text" if report.evidence_kind == "text" else None,
        "evidenceText": report.evidence_text or None,
        "recoveryMethod": report.recovery_method,
        "catchupEventKey": report.catchup_event_key,
        "alternativeSession": alternative_session,
        "evidenceImageUrl": evidence_url or None,
        "previousAbsences": previous_absences_override if previous_absences_override is not None else report.previous_absences,
        "attendanceRate": attendance_rate,
        "coachNote": report.coach_note,
        "coachNotes": report.coach_note,
        "decisionDate": report.updated_at.date().isoformat() if status != CoachAbsenceReport.STATUS_PENDING else None,
        "decisionBy": report.owner_name if status != CoachAbsenceReport.STATUS_PENDING else None,
    }
