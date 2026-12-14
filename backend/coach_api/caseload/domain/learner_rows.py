"""Caseload learner row shaping: metric snapshots, schedule and start dates, latest activity and the learner card payload. Pure: works on values the caller already loaded."""

from __future__ import annotations

from typing import TYPE_CHECKING

from coach_api.caseload.domain.status import build_risk_flags
from coach_api.caseload.domain.status import determine_performance_status
from coach_api.caseload.domain.status import normalize_program_status
from coach_api.shared.domain.dates import format_date
from coach_api.shared.domain.dates import format_date_value
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import build_initials
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import percentage
from coach_api.shared.domain.values import to_int
from coach_api.shared.domain.values import to_number
from datetime import date
from datetime import datetime
from datetime import time
from types import SimpleNamespace
import re

if TYPE_CHECKING:  # annotation only; the domain never loads Django models
    from learner_api.models import LearnerProfile


def profile_prefers_apprenticeship_source(profile: LearnerProfile | SimpleNamespace) -> bool:
    programme = clean_text(getattr(profile, "programme", "")).casefold()
    lifecycle = clean_text(getattr(profile, "lifecycle_status", "")).casefold()
    return "apprentice" in programme or programme.startswith("apm") or lifecycle == "onboarding"


def caseload_schedule_values(row) -> tuple[object, object, object]:
    """Return the SSOT plan total and learner window for coach payloads.

    ``LearnerProfile`` is a projection.  The enrolment source row is the
    authoritative bridge to Aptem and may contain the learner-specific text
    dates while the profile's cohort-window mirror is blank.  Prefer the
    source row, then fall back to the profile, without fabricating a date.
    """
    contract = getattr(row, "_caseload_contract", None)
    source = getattr(row, "_caseload_source", None)

    def first_value(*names):
        for owner in (contract, source, row):
            if owner is None:
                continue
            for name in names:
                value = owner.get(name) if isinstance(owner, dict) else getattr(owner, name, None)
                if value not in (None, "") and clean_text(value).casefold() not in {"none", "null", "--", "n/a"}:
                    return value
        return None

    planned = first_value("training_plan_planned_hours", "planned_hours")
    start = first_value("program_start_date", "start_date", "learner_start_date")
    end = first_value(
        "planned_end_date", "end_date", "learner_end_date",
        "apprenticeship_end_date", "practical_period_end_date",
    )
    return planned, start, end


def caseload_profile_start_date(row):
    """Only Created_users.Learner_start_date, from the bulk enrolment lookup."""
    source = getattr(row, "_caseload_source", None)
    value = getattr(source, "learner_start_date", None)
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or not value.strip():
        return None
    # Parse the complete value: a valid date prefix must not hide invalid text.
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def caseload_display_start_date(row):
    """Compatibility display alias of the canonical enrolment start date."""
    return format_date(caseload_profile_start_date(row))


def latest_learning_activity(progress_entries: list[dict], activity_entries: list[dict]) -> dict | None:
    """Return the newest real learner action across progress and activity feeds."""
    def activity_instant(value):
        if isinstance(value, (date, datetime)):
            return value
        try:
            return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return parse_date_value(value)

    candidates = []
    for entry in [*progress_entries, *activity_entries]:
        if not isinstance(entry, dict):
            continue
        occurred_at = next(
            (
                activity_instant(entry.get(field))
                for field in ("submittedAt", "at", "completedAt", "startedAt", "date", "createdAt")
                if entry.get(field)
            ),
            None,
        )
        if not occurred_at:
            continue
        if isinstance(occurred_at, date) and not isinstance(occurred_at, datetime):
            sort_value = datetime.combine(occurred_at, time.min)
        else:
            sort_value = occurred_at.replace(tzinfo=None) if occurred_at.tzinfo else occurred_at
        title = clean_text(
            entry.get("componentTitle")
            or entry.get("title")
            or entry.get("quizTitle")
            or entry.get("activityTitle")
        ) or clean_text(entry.get("kind")) or "Learning activity"
        candidates.append((sort_value, occurred_at, title))

    if not candidates:
        return None
    _, occurred_at, title = max(candidates, key=lambda candidate: candidate[0])
    return {
        "date": occurred_at.isoformat(),
        "display": format_date_value(occurred_at),
        "label": title,
    }


def apply_latest_learning_activity(payload: dict, activity: dict | None) -> dict:
    if not activity:
        return payload
    payload["lastActivityDate"] = activity["date"]
    payload["lastActivity"] = activity["display"]
    payload["lastActivityLabel"] = activity["label"]
    return payload


def case_file_table_metrics_snapshot(row, payload: dict) -> dict:
    """Capture the exact Case File header metrics before list enrichments."""
    snapshot = {
        key: payload.get(key)
        for key in (
            "otjhTarget", "otjhPlanned", "ksbCompleted", "ksbTarget",
            "ksbProgress", "ksbProgressAvailable", "ksbStatus",
        )
    }
    source = getattr(row, "_caseload_source", None)
    source_plan = to_number(getattr(source, "planned_hours", None))
    if source_plan > 0:
        snapshot["otjhTarget"] = source_plan
        snapshot["otjhPlanned"] = source_plan
    return snapshot


def restore_case_file_table_metrics(payload: dict, case_file_snapshot: dict) -> dict:
    """Keep the caseload table aligned with the learner Case File header.

    Canonical enrichment supplies programme activity and actual hours, but its
    Restore the source learner's planned hours (the Case File fallback when the
    canonical plan is unavailable) and its evidence-coverage KSB measure.
    """
    target = to_number(case_file_snapshot.get("otjhTarget"))
    if target > 0:
        payload["otjhTarget"] = target
        payload["otjhPlanned"] = case_file_snapshot.get("otjhPlanned") or target
    if case_file_snapshot.get("ksbProgressAvailable"):
        for key in ("ksbCompleted", "ksbTarget", "ksbProgress", "ksbProgressAvailable", "ksbStatus"):
            payload[key] = case_file_snapshot.get(key)
    return payload


def apply_aptem_variance_status(payload: dict, aptem_id) -> dict:
    """Set Aptem OTJH variance and RAG status from actual minus target."""
    if aptem_id in (None, ""):
        return payload
    actual = to_number(payload.get("otjhCompleted"))
    target = to_number(payload.get("otjhTarget"))
    if target <= 0:
        return payload

    variance = round(actual - target, 2)
    payload["otjhVariance"] = variance
    shortfall = -variance
    if shortfall >= 40:
        payload["otjhStatus"] = "At Risk"
    elif shortfall >= 20:
        payload["otjhStatus"] = "Need Attention"
    else:
        payload["otjhStatus"] = "On Track"
    return payload


def apply_evidenced_ksb_count(payload: dict, evidenced: int | None) -> dict:
    """Attach the audit KSB count without corrupting curriculum progress.

    Sent as a count rather than a percentage, matching what the learner's own
    workspace shows: the audit KSB mapping spans several standards and carries
    no per-learner denominator.  It therefore must not replace ``ksbCompleted``:
    that field and ``ksbTarget`` are parent-code curriculum figures, while the
    audit count contains distinct detailed codes.  Mixing them produced rows
    such as ``28 / 16`` with a separately capped 100% progress value.
    """
    if evidenced is None:
        return payload
    payload["ksbEvidencedCount"] = evidenced
    payload["ksbSource"] = "audit"
    return payload


def apply_attendance_summary(payload: dict, metrics: dict | None) -> dict:
    """Overlay the one canonical attendance summary on a serialized learner.

    ``metrics`` comes from ``dashboard_attendance_rows``, joined by the same
    stable LearnerProfile id every other dashboard enrichment uses. This is
    the only place attendance is written onto the dashboard learner payload,
    so the response never carries two attendance figures for the frontend to
    reconcile. A missing/failed lookup leaves the unavailable placeholder
    from ``serialize_caseload_dashboard_learner`` rather than a fake 0.
    """
    if not metrics:
        return payload
    has_attendance = bool(metrics.get("hasAttendance")) and metrics.get("attendance") is not None
    if not has_attendance:
        return payload
    payload["attendanceRate"] = to_number(metrics.get("attendance"))
    payload["attendanceRateAvailable"] = True
    payload["attendancePresent"] = metrics.get("present")
    payload["attendanceSessions"] = metrics.get("sessions")
    payload["attendanceAbsent"] = metrics.get("absent")
    payload["attendanceLastSession"] = metrics.get("lastSession")
    payload["attendanceLastSessionDate"] = metrics.get("lastSessionDate")
    return payload


def serialize_learner(row: dict) -> dict:
    hours_progress = percentage(row["completed_hours"], row["minimum_hours"] or row["planned_hours"])
    component_progress = percentage(row["completed_components"], row["target_components"])
    ksb_progress = percentage(row["total_completed_ksb"], row["total_target_ksb"])
    performance_status = determine_performance_status(row, hours_progress, ksb_progress, component_progress)
    cohort_name = (row["cohort_name"] or "").strip() or "Unassigned cohort"
    group_name = (row["group_name"] or "").strip() or "General"
    cohort_id = re.sub(r"[^a-z0-9]+", "-", cohort_name.lower()).strip("-") or "unassigned"
    evidence_count = (
        to_int(row["assignment_evidence"])
        + to_int(row["lms_evidence"])
        + to_int(row["extra_evidence"])
    )
    risk_flags = build_risk_flags(row, hours_progress, ksb_progress)

    return {
        "id": str(row["learner_id"]),
        "name": row["full_name"] or "Unknown learner",
        "initials": build_initials(row["full_name"]),
        "employer": row["organization_name"] or "Employer not set",
        "cohortId": cohort_id,
        "cohortName": cohort_name,
        "group": group_name,
        "status": performance_status,
        "enrollmentStatus": normalize_program_status(row["program_status"]),
        "riskFlags": risk_flags,
        "overallProgress": hours_progress,
        "attendanceRate": component_progress,
        "otjhCompleted": to_int(row["completed_hours"]),
        "otjhTarget": max(to_int(row["minimum_hours"]), to_int(row["planned_hours"]), 1),
        "otjhMinimum": to_int(row["minimum_hours"]),
        "otjhPlanned": to_int(row["planned_hours"]),
        "otjhSubmitted": to_int(row["submitted_hours"]),
        "otjhForecast": to_int(row["forecast_hours"]),
        "otjhExpected": to_int(row["expected_hours"]),
        "otjhProgressHours": row["progress_hours"] or "",
        "otjhStatus": row["otjh_status"] or "",
        "ksbCompleted": to_int(row["total_completed_ksb"]),
        "ksbTarget": to_int(row["total_target_ksb"]),
        "ksbStatus": row["ksb_status"] or "",
        "ksbProgress": ksb_progress,
        "evidenceCount": evidence_count,
        "nextCoaching": format_date(row["end_date"]),
        "nextReview": format_date(row["gateway_review_date"]),
        "lastContact": row["owner_name"] or "--",
        "lastAttendanceDate": format_date(row["start_date"]),
        "lastProgressReview": format_date(row["gateway_review_date"]),
        "lastReview": format_date(row["gateway_review_date"]),
        "lastCoachingSession": format_date(row["end_date"]),
        "lastSubmittedEvidence": "--",
        "recentFlag": risk_flags[0] if risk_flags else None,
        "email": row["learner_email"] or None,
        "employerEmail": row["employer_email"] or row["manager_email"] or None,
        "employerPhone": str(row["owner_phone"]) if row["owner_phone"] not in (None, "") else None,
        "progressVariance": row["progress_variance"] or "0%",
        "startDate": format_date(row["start_date"]),
        "gatewayReviewDate": format_date(row["gateway_review_date"]),
        "plannedEndDate": format_date(row["end_date"]),
        "coachName": row["owner_name"] or "Med Maher",
        "coachEmail": row["owner_email"] or "",
        "rawProgramStatus": row["program_status"] or "",
        "coachRag": row["coach_rag"] or "",
    }
