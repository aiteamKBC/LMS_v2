"""Attendance detail and register reads."""

from coach_api.attendance.domain.metrics import build_attendance_detail_summary_payload
from coach_api.attendance.domain.metrics import coach_verified_teams_attendance_rows
from coach_api.attendance.domain.metrics import empty_attendance_detail_summary
from coach_api.attendance.domain.metrics import normalize_attendance_detail_status
from coach_api.attendance.domain.metrics import serialize_attendance_register_row
from coach_api.shared.domain.dates import format_date_value
from coach_api.shared.domain.dates import format_iso_date_value
from coach_api.shared.domain.dates import format_time_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import is_truthy_value
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import to_int
from coach_api.shared.infrastructure.log import logger
from learner_api.attendance import fetch_recent_kbc_attendance_rows
from learner_api.teams_attendance import fetch_verified_teams_attendance_rows


def fetch_learner_absence_data(email_keys: list[str]) -> dict:
    """Compatibility adapter over the canonical attendance register."""
    data = fetch_attendance_detail_summary_data([], email_keys)
    return {
        "metrics": data["metrics"],
        "records": {},
        "trends": data["trends"],
    }


def fetch_attendance_detail_summary_data(
    learner_ids: list[int], email_keys: list[str], *, include_reported_participants: bool = False,
) -> dict:
    ids = sorted({int(learner_id) for learner_id in learner_ids if learner_id})
    emails = sorted({normalize_email(email) for email in email_keys if normalize_email(email)})
    empty = empty_attendance_detail_summary()
    if not ids and not emails:
        return empty

    if include_reported_participants:
        rows = fetch_verified_teams_attendance_rows(ids, emails, include_reported_participants=True)
    else:
        rows = fetch_verified_teams_attendance_rows(ids, emails)
    return build_attendance_detail_summary_payload(rows)


def coach_attendance_register_rows(caseload_rows) -> list[dict]:
    """Build the coach register from the canonical learner lecture register."""
    from learner_api.attendance_lectures import lecture_register

    result: list[dict] = []
    for profile in caseload_rows:
        source = getattr(profile, "_caseload_source", None)
        if source is None:
            continue
        try:
            result.extend(serialize_attendance_register_row(item) for item in lecture_register(source))
        except Exception:
            logger.exception("coach_attendance_register_learner_failed learner_id=%s", profile.id)
    return result


def coach_last_four_attendance_rows(attendance_data: dict, caseload_rows, aptem_by_profile: dict[int, int]) -> list[dict]:
    """Use KBC for Aptem-linked learners and verified Teams for everyone else."""
    aptem_profile_ids = {str(profile_id) for profile_id in aptem_by_profile}
    result = [
        row for row in coach_verified_teams_attendance_rows(attendance_data)
        if row["learnerId"] not in aptem_profile_ids
    ]
    rows_by_profile = {int(row.id): row for row in caseload_rows or []}
    kbc_learners = []
    for profile_id, aptem_id in aptem_by_profile.items():
        profile = rows_by_profile.get(profile_id)
        if profile is None:
            continue
        kbc_learners.append({
            "aptem_id": aptem_id,
            "learner_id": profile_id,
            "learner_name": clean_text(getattr(profile, "full_name", None)),
            "learner_email": normalize_email(getattr(profile, "email", None)),
        })
    try:
        result.extend(
            serialize_attendance_register_row(row)
            for row in fetch_recent_kbc_attendance_rows(kbc_learners, limit=4)
        )
    except Exception as exc:  # noqa: BLE001
        # KBC is an optional read source for this projection. Do not replace a
        # failed/missing KBC result with another learner identity or Teams data.
        logger.warning("Could not read recent KBC attendance for coach caseload: %s", exc)
    return result


def fetch_attendance_detail_rows(learner: dict) -> list[dict]:
    rows = fetch_verified_teams_attendance_rows(
        [to_int(learner.get("id"))],
        [normalize_email(learner.get("email"))],
        include_reported_participants=True,
    )

    return [
        {
            "learnerId": clean_text(row.get("learner_id")),
            "learnerName": clean_text(row.get("learner_name")) or learner.get("name", ""),
            "learnerEmail": clean_text(row.get("learner_email")) or learner.get("email", ""),
            "sessionId": clean_text(row.get("session_id")) or "--",
            "sessionTitle": clean_text(row.get("session_title")) or "--",
            "sessionType": clean_text(row.get("session_type")) or "--",
            "sessionDate": format_iso_date_value(row.get("session_date")),
            "sessionDateLabel": format_date_value(row.get("session_date")),
            "startTime": format_time_value(row.get("session_start_time")) or "--",
            "endTime": format_time_value(row.get("session_end_time")) or "--",
            "status": normalize_attendance_detail_status(row.get("attendance_status")),
            "reason": clean_text(row.get("absence_reason")) or "--",
            "catchupCompleted": is_truthy_value(row.get("catchup_completed")),
            "attendedSeconds": to_int(row.get("attended_seconds")),
        }
        for row in rows
    ]
