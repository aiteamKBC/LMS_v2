"""Attendance context and evidence routing for absence reports."""

from coach_api.attendance.domain.metrics import normalize_attendance_detail_status
from coach_api.attendance.infrastructure.details import fetch_attendance_detail_summary_data
from coach_api.caseload.infrastructure.profiles import fetch_source_schedule_rows
from coach_api.caseload.infrastructure.profiles import resolve_caseload_source_row
from coach_api.models import CoachAbsenceReport
from coach_api.shared.domain.dates import format_iso_date
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import percentage
from coach_api.shared.domain.values import to_int
from datetime import date
from datetime import datetime
from django.conf import settings
from learner_api.evidence_storage import azure_configured
from learner_api.evidence_storage import blob_url
from learner_api.evidence_storage import move_blob
from learner_api.evidence_storage import parse_blob_url


def fetch_absence_report_attendance_rates(learner_ids: list[int], learner_emails: list[str]) -> dict:
    detail_data = fetch_attendance_detail_summary_data(learner_ids, learner_emails)
    by_id: dict[int, int | None] = {}
    by_email: dict[str, int | None] = {}

    for learner_id, metrics in detail_data["metricsById"].items():
        present = to_int(metrics.get("present"))
        absent = to_int(metrics.get("absent"))
        recorded_sessions = present + absent
        by_id[learner_id] = percentage(present, recorded_sessions) if recorded_sessions else None

    for email_key, metrics in detail_data["metrics"].items():
        present = to_int(metrics.get("present"))
        absent = to_int(metrics.get("absent"))
        recorded_sessions = present + absent
        if email_key:
            by_email[email_key] = percentage(present, recorded_sessions) if recorded_sessions else None

    return {"by_id": by_id, "by_email": by_email}


def fetch_absence_report_attendance_data(profiles, reports) -> dict:
    """Read report metrics from the persisted canonical register in bulk."""
    relevant_ids = {int(report.learner_profile_id) for report in reports}
    scoped_profiles = [profile for profile in profiles if int(profile.id) in relevant_ids]
    commercial_rows, enrolment_rows = fetch_source_schedule_rows(scoped_profiles)
    for profile in scoped_profiles:
        profile._caseload_source = resolve_caseload_source_row(
            profile,
            commercial_rows=commercial_rows,
            enrolment_rows=enrolment_rows,
        )

    from coach_api.bulk_register import group_contracts
    contracts = group_contracts([
        profile for profile in scoped_profiles
        if getattr(profile, "_caseload_source", None) is not None
    ])
    by_id = {}
    by_email = {}
    history_by_id = {}
    for profile in scoped_profiles:
        contract = contracts.get(str(profile.id))
        if not contract:
            continue
        rate = contract.get("summary", {}).get("attendanceRate")
        by_id[int(profile.id)] = rate
        email_key = normalize_email(profile.email)
        if email_key:
            by_email[email_key] = rate
        history_by_id[int(profile.id)] = contract.get("history", [])

    return {"by_id": by_id, "by_email": by_email, "history_by_id": history_by_id}


def count_previous_absences_from_detail_rows(rows: list[dict], before_date: date | None) -> int:
    seen = set()
    previous_absences = 0
    for row in rows:
        parsed_date = parse_date_value(row.get("session_date") or row.get("sessionDate"))
        session_date = parsed_date.date() if isinstance(parsed_date, datetime) else parsed_date
        row_key = (
            clean_text(row.get("learner_id")),
            normalize_email(row.get("learner_email")),
            format_iso_date(session_date),
            clean_text(row.get("session_start_time") or row.get("startTime")),
        )
        if row_key in seen:
            continue
        seen.add(row_key)
        if (
            before_date
            and session_date
            and session_date < before_date
            and normalize_attendance_detail_status(row.get("attendance_status") or row.get("status")) == "absent"
            and row.get("counted", True) is not False
        ):
            previous_absences += 1
    return previous_absences


def route_absence_report_evidence(report: CoachAbsenceReport, status: str):
    """Move cloud evidence to the container matching the coach's decision."""
    original_blob_location = parse_blob_url(report.evidence_image_url)
    if not original_blob_location:
        return None
    if not azure_configured():
        raise RuntimeError("Evidence storage is not configured.")
    destination_container = (
        settings.AZURE_APPROVED_CONTAINER
        if status == CoachAbsenceReport.STATUS_APPROVED
        else settings.AZURE_REJECTED_CONTAINER
    )
    source_container, blob_name = original_blob_location
    move_blob(source_container, destination_container, blob_name)
    report.evidence_image_url = blob_url(destination_container, blob_name)
    return source_container, destination_container, blob_name
