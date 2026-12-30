"""Attendance for a caseload: the combined summaries the learner pages use, and KBC
register rates keyed by LearnerProfile id with an email fallback.
"""

from coach_api.attendance.domain.metrics import build_attendance_metrics_from_detail_rows
from coach_api.attendance.infrastructure.kbc import fetch_attendance_data
from coach_api.caseload.infrastructure.aptem_ids import caseload_aptem_ids
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.infrastructure.log import logger

from learner_api.attendance import fetch_kbc_attendance_rates


def caseload_canonical_attendance(rows) -> dict[int, dict]:
    """Return the exact combined attendance summaries used by learner pages."""
    scoped = [
        row for row in rows or []
        if getattr(row, "_caseload_source", None) is not None
    ]
    if not scoped:
        return {}
    from coach_api.attendance_group import group_contracts
    result = {}
    for profile_id, contract in group_contracts(scoped).items():
        counted = [row for row in contract.get("history", []) if row.get("counted")]
        metrics = build_attendance_metrics_from_detail_rows([{
            "session_date": row.get("sessionDate"),
            "session_start_time": row.get("startTime"),
            "attendance_status": row.get("status"),
            "absence_reason": row.get("absenceReason"),
        } for row in counted])
        metrics["attendanceRate"] = contract.get("summary", {}).get("attendanceRate")
        result[int(profile_id)] = metrics
    return result


def caseload_kbc_attendance_rates(rows) -> tuple[dict[int, int], dict[int, dict]]:
    """Return KBC attendance metrics keyed by LearnerProfile id.

    The coach caseload table must use the KBC register for learners that have
    an Aptem identity. Keep the profile-to-Aptem mapping alongside the metrics
    so a learner with no KBC rows is not silently filled from Teams data.
    """
    aptem_by_profile = caseload_aptem_ids(rows)
    if not aptem_by_profile:
        return {}, {}
    try:
        rates = fetch_kbc_attendance_rates(aptem_by_profile.values())
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read KBC attendance rates for coach caseload: %s", exc)
        rates = {}

    # Some KBC register imports carry a valid email but an empty or legacy ID.
    # Use the same KBC table's email index as a fallback, never the Teams
    # attendance projection.
    email_metrics: dict[str, dict] = {}
    email_keys = [normalize_email(getattr(row, "email", None)) for row in rows or []]
    email_keys = [email for email in email_keys if email]
    if email_keys:
        try:
            email_metrics = fetch_attendance_data(email_keys).get("metrics", {})
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not read KBC attendance rates by email: %s", exc)

    rows_by_profile = {int(row.id): row for row in rows or []}
    return aptem_by_profile, {
        profile_id: rates.get(str(aptem_id))
        or email_metrics.get(normalize_email(getattr(rows_by_profile[profile_id], "email", None)))
        for profile_id, aptem_id in aptem_by_profile.items()
        if rates.get(str(aptem_id))
        or email_metrics.get(normalize_email(getattr(rows_by_profile[profile_id], "email", None)))
    }
