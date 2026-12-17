"""Teams meeting attendance: matching attendance rows to expected people and naming each participant's status. Pure: no Django, DB or Graph."""

from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_person_name


COACH_MEETING_ATTENDANCE_STATUSES = {"attended", "absent", "pending", "extra"}


def coach_attendance_match_value(value: str | None) -> str:
    email = clean_email(value)
    if email:
        return f"email:{email}"
    name = normalize_person_name(value)
    return f"name:{name}" if name else ""


def coach_attendance_record_matches_expected(record: dict, expected: dict) -> bool:
    expected_email = clean_email(expected.get("email"))
    record_email = clean_email(record.get("email"))
    if expected_email and record_email and expected_email == record_email:
        return True
    expected_name = normalize_person_name(expected.get("displayName") or expected.get("name"))
    record_name = normalize_person_name(record.get("displayName"))
    return bool(expected_name and record_name and expected_name == record_name)


def coach_attendance_record_confirms_expected(record: dict, expected: dict) -> bool:
    """Stricter than coach_attendance_record_matches_expected above.

    That function is used to build the attendance-tracker UI (present the
    coach with a best-effort row per expected attendee), and deliberately
    falls back to a normalized display-name match when email is missing --
    reasonable for a display hint, not for deciding a review's lifecycle.

    This one is the only thing allowed to say "the coach/learner genuinely
    attended" for the purpose of the scheduled -> in-progress transition
    (apply_teams_attendance_status_transition). No Microsoft/Entra object id
    is stored for any coach or learner account today (that would need a new
    field/migration, out of scope here), so a verified email match is the
    strongest identity available without one -- a name-only match is never
    sufficient, since two different people can share a display name.
    """
    expected_email = clean_email(expected.get("email"))
    record_email = clean_email(record.get("email"))
    return bool(expected_email and record_email and expected_email == record_email)


def coach_attendance_participant_key(row: dict, index: int) -> str:
    row_id = clean_text(row.get("id"))
    if row_id:
        return row_id
    role = clean_text(row.get("role")).lower() or "attendee"
    email = clean_email(row.get("email"))
    if email:
        return f"{role}:email:{email}"
    name = normalize_person_name(row.get("displayName") or row.get("name"))
    if name:
        return f"{role}:name:{name}"
    return f"{role}:row:{index}"


def normalise_coach_attendance_status(row: dict) -> str:
    status = clean_text(row.get("status")).lower()
    if status in COACH_MEETING_ATTENDANCE_STATUSES:
        return status
    if row.get("expected") and row.get("attended"):
        return "attended"
    if row.get("expected"):
        return "absent"
    return "extra" if row.get("attended") else "pending"
