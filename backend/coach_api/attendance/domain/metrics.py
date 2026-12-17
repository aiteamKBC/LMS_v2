"""Attendance rules: who counts, rate to risk, trends, register rows and per-learner summaries. Pure: no Django, DB or Graph."""

from coach_api.shared.domain.dates import format_date
from coach_api.shared.domain.dates import format_date_value
from coach_api.shared.domain.dates import format_iso_date
from coach_api.shared.domain.dates import format_iso_date_value
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import is_truthy_value
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import percentage
from coach_api.shared.domain.values import to_int
from datetime import datetime
from datetime import timedelta


ATTENDANCE_INCLUDED_STATUSES = {"active", "break"}


def should_include_in_attendance_metrics(learner: dict) -> bool:
    return learner["enrollmentStatus"] == "active"


def attendance_risk_from_rate(rate: int | None) -> str | None:
    if rate is None:
        return None
    if rate >= 90:
        return "green"
    if rate >= 80:
        return "amber"
    return "red"


def attendance_trend_from_records(records: list[dict]) -> str:
    if len(records) < 2:
        return "stable"

    recent = records[:4]
    previous = records[4:8]
    if not previous:
        return "up" if recent[0]["attendance"] == 1 else "down"

    recent_rate = sum(row["attendance"] for row in recent) / len(recent)
    previous_rate = sum(row["attendance"] for row in previous) / len(previous)
    if recent_rate > previous_rate + 0.05:
        return "up"
    if recent_rate < previous_rate - 0.05:
        return "down"
    return "stable"


def build_trend_point(row: dict) -> dict:
    attended = to_int(row["attended"])
    absent = to_int(row["absent"])
    total = attended + absent
    return {
        "label": row["label"],
        "value": percentage(absent, total),
        "sessionDate": format_iso_date(row["period"]),
        "attended": attended,
        "absent": absent,
        "onBreak": 0,
    }


def build_attendance_metrics_from_detail_rows(rows: list[dict]) -> dict:
    rows = sorted(
        rows,
        key=lambda item: (
            parse_date_value(item.get("session_date")) or datetime.min,
            clean_text(item.get("session_start_time")),
        ),
        reverse=True,
    )
    present = sum(1 for row in rows if normalize_attendance_detail_status(row.get("attendance_status")) == "present")
    absent = sum(1 for row in rows if normalize_attendance_detail_status(row.get("attendance_status")) == "absent")
    late = sum(1 for row in rows if to_int(row.get("minutes_late")) > 0)
    catchup = sum(1 for row in rows if is_truthy_value(row.get("catchup_completed")))
    absence_reasons: dict[str, int] = {}
    authorised_absent = 0
    unauthorised_absent = 0
    for row in rows:
        if normalize_attendance_detail_status(row.get("attendance_status")) != "absent":
            continue
        reason = clean_text(row.get("absence_reason"))
        if reason and reason.lower() not in {"--", "none", "n/a", "no reason", "no reason provided"}:
            authorised_absent += 1
            label = reason[:80]
        else:
            unauthorised_absent += 1
            label = "No Reason Provided"
        absence_reasons[label] = absence_reasons.get(label, 0) + 1
    last_session_date = None
    for row in rows:
        parsed_date = parse_date_value(row.get("session_date"))
        if parsed_date:
            last_session_date = parsed_date.date() if isinstance(parsed_date, datetime) else parsed_date
            break

    consecutive_missed = 0
    for row in rows:
        status = normalize_attendance_detail_status(row.get("attendance_status"))
        if status == "absent":
            consecutive_missed += 1
        elif status == "present":
            break

    recorded_sessions = present + absent
    attendance_rate = percentage(present, recorded_sessions) if recorded_sessions else None
    return {
        "sessions": len(rows),
        "present": present,
        "absent": absent,
        "late": late,
        "catchup": catchup,
        "authorisedAbsent": authorised_absent,
        "unauthorisedAbsent": unauthorised_absent,
        "absenceReasons": absence_reasons,
        "risk": attendance_risk_from_rate(attendance_rate),
        "lastSessionDate": format_iso_date(last_session_date),
        "lastSession": format_date(last_session_date),
        "consecutiveMissed": consecutive_missed,
    }


def empty_attendance_detail_summary() -> dict:
    return {
        "metrics": {},
        "metricsById": {},
        "records": {},
        "recordsById": {},
        "trends": {"week": [], "month": [], "year": []},
        "rows": [],
    }


def build_attendance_detail_summary_payload(rows: list[dict]) -> dict:
    rows_by_id: dict[int, list[dict]] = {}
    rows_by_email: dict[str, list[dict]] = {}
    for row in rows:
        learner_id = to_int(row.get("learner_id"))
        email_key = normalize_email(row.get("learner_email"))
        if learner_id:
            rows_by_id.setdefault(learner_id, []).append(row)
        if email_key:
            rows_by_email.setdefault(email_key, []).append(row)

    metrics_by_id = {
        learner_id: build_attendance_metrics_from_detail_rows(items)
        for learner_id, items in rows_by_id.items()
    }
    metrics_by_email = {
        email: build_attendance_metrics_from_detail_rows(items)
        for email, items in rows_by_email.items()
    }

    trend_groups: dict[str, dict[tuple, dict]] = {"week": {}, "month": {}, "year": {}}
    for row in rows:
        status = normalize_attendance_detail_status(row.get("attendance_status"))
        if status not in {"present", "absent"}:
            continue
        parsed_date = parse_date_value(row.get("session_date"))
        if not parsed_date:
            continue
        session_date = parsed_date.date() if isinstance(parsed_date, datetime) else parsed_date
        week_start = session_date - timedelta(days=session_date.weekday())
        group_keys = {
            "week": ((week_start.year, week_start.isocalendar().week), week_start, f"W{week_start.isocalendar().week:02d}"),
            "month": ((session_date.year, session_date.month), session_date.replace(day=1), session_date.strftime("%b %Y")),
            "year": ((session_date.year,), session_date.replace(month=1, day=1), str(session_date.year)),
        }
        for view, (key, period, label) in group_keys.items():
            group = trend_groups[view].setdefault(key, {"period": period, "label": label, "attended": 0, "absent": 0})
            if status == "present":
                group["attended"] += 1
            else:
                group["absent"] += 1

    trends: dict[str, list[dict]] = {"week": [], "month": [], "year": []}
    for view, groups in trend_groups.items():
        for group in sorted(groups.values(), key=lambda item: item["period"]):
            total = group["attended"] + group["absent"]
            trends[view].append({
                "label": group["label"],
                "value": percentage(group["absent"], total),
                "sessionDate": format_iso_date(group["period"]),
                "attended": group["attended"],
                "absent": group["absent"],
                "onBreak": 0,
            })

    return {
        "metrics": metrics_by_email,
        "metricsById": metrics_by_id,
        "records": rows_by_email,
        "recordsById": rows_by_id,
        "trends": trends,
        "rows": rows,
    }


def filter_attendance_detail_summary_data(summary_data: dict, learner_ids: list[int], email_keys: list[str]) -> dict:
    ids = {int(learner_id) for learner_id in learner_ids if learner_id}
    emails = {normalize_email(email) for email in email_keys if normalize_email(email)}
    if not ids and not emails:
        return empty_attendance_detail_summary()

    rows = [
        row
        for row in summary_data.get("rows", [])
        if (to_int(row.get("learner_id")) in ids) or (normalize_email(row.get("learner_email")) in emails)
    ]
    return build_attendance_detail_summary_payload(rows)


def serialize_attendance_learner(
    learner: dict,
    attendance_metrics: dict | None,
    catchup_count: int = 0,
) -> dict:
    sessions = attendance_metrics.get("sessions", 0) if attendance_metrics else 0
    present = attendance_metrics.get("present", 0) if attendance_metrics else 0
    absent = attendance_metrics.get("absent", 0) if attendance_metrics else 0
    recorded_sessions = present + absent
    attendance_rate = percentage(present, recorded_sessions) if recorded_sessions else None
    risk = attendance_metrics.get("risk") if attendance_metrics else None
    if risk not in {"green", "amber", "red"}:
        risk = attendance_risk_from_rate(attendance_rate)

    return {
        "id": learner["id"],
        "learner": learner["name"],
        "initials": learner["initials"],
        "learnerType": learner.get("learnerType"),
        "enrolmentId": learner.get("enrolmentId"),
        "currentModule": learner.get("currentModule"),
        "currentWeek": learner.get("currentWeek"),
        "componentsTargetToDate": learner.get("componentsTargetToDate"),
        "email": learner.get("email"),
        "programme": learner.get("programmeName") or learner["cohortName"],
        "programmeId": learner.get("programmeId"),
        "cohort": learner["cohortName"],
        "group": learner["group"],
        "groupName": learner.get("groupName") or learner["group"],
        "groupId": learner.get("groupId"),
        "programStatus": learner["rawProgramStatus"],
        "enrollmentStatus": learner["enrollmentStatus"],
        "isOnBreak": learner["enrollmentStatus"] == "break",
        "includedInAttendanceMetrics": should_include_in_attendance_metrics(learner),
        "attendance": attendance_rate,
        "sessions": sessions if sessions else None,
        "present": present if sessions else None,
        "absent": absent if sessions else None,
        "late": attendance_metrics.get("late", 0) if attendance_metrics else None,
        "catchup": max(catchup_count, attendance_metrics.get("catchup", 0) if attendance_metrics else 0),
        "authorisedAbsent": attendance_metrics.get("authorisedAbsent", 0) if attendance_metrics else None,
        "unauthorisedAbsent": attendance_metrics.get("unauthorisedAbsent", 0) if attendance_metrics else None,
        "absenceReasons": attendance_metrics.get("absenceReasons", {}) if attendance_metrics else {},
        "risk": risk,
        "employer": learner["employer"],
        "overallProgress": learner["overallProgress"],
        "otjhCompleted": learner["otjhCompleted"],
        "otjhTarget": learner["otjhPlanned"] or learner["otjhTarget"],
        "ksbProgress": learner["ksbProgress"],
        "lastSession": attendance_metrics.get("lastSession", "--") if attendance_metrics else "--",
        "lastSessionDate": attendance_metrics.get("lastSessionDate") if attendance_metrics else None,
        "nextSession": "--",
        "consecutiveMissed": attendance_metrics.get("consecutiveMissed", 0) if attendance_metrics else None,
        "hasAttendance": bool(sessions),
    }


def normalize_attendance_detail_status(value) -> str:
    text = clean_text(value).lower()
    if text in {"1", "true", "yes", "y", "present", "attended", "attend", "late"}:
        return "present"
    if text in {"0", "false", "no", "n", "absent", "missed", "did not attend", "non-attendance"}:
        return "absent"
    return text or "--"


def serialize_attendance_register_row(row: dict) -> dict:
    return {
        "learnerId": clean_text(row.get("learner_id")),
        "learnerName": clean_text(row.get("learner_name")) or "Learner",
        "learnerEmail": clean_text(row.get("learner_email")),
        "sessionId": clean_text(row.get("session_id")) or "--",
        "sessionTitle": clean_text(row.get("session_title")) or "Live session",
        "subjectId": clean_text(row.get("module_catalogue_id") or row.get("module_id") or row.get("live_session_id") or row.get("session_id")),
        "subjectTitle": clean_text(row.get("module_title")) or clean_text(row.get("session_title")) or "Live session",
        "sessionDate": format_iso_date_value(row.get("session_date")),
        "sessionDateLabel": format_date_value(row.get("session_date")),
        "status": normalize_attendance_detail_status(row.get("attendance_status")),
    }


def coach_verified_teams_attendance_rows(attendance_data: dict) -> list[dict]:
    """Project verified Teams occurrences into the overview's stable contract."""
    result: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for row in attendance_data.get("rows") or []:
        serialized = serialize_attendance_register_row(row)
        if serialized["status"] not in {"present", "absent"}:
            continue
        identity = (serialized["learnerId"], serialized["sessionId"])
        if not all(identity) or identity in seen:
            continue
        seen.add(identity)
        result.append(serialized)
    return result
