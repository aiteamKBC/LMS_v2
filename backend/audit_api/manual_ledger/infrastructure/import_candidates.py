"""Collect source rows a month can import into the journal, and the assignment values an auto-import writes.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
from audit_api.last_audit_ledger_views import (
    ACTIVITIES,
    ACTIVITY_RESULTS,
    GROUPS,
    GROUP_LEARNERS,
    LEARNER_ATTENDANCE,
    _activity_category,
    _dict_rows,
    _duration_min_sql,
    _is_completed,
)
from audit_api.manual_ledger.domain.ledger_rules import (
    _clamped_hours,
    _num,
    _readable_status,
    _submission_time,
)
from audit_api.manual_ledger.domain.row_validation import _valid_date, _valid_title
from audit_api.manual_ledger.infrastructure.ledger_reads import _source_attendance_rows
from audit_api.manual_ledger.infrastructure.ledger_tables import (
    GROUP_ACTIVITIES,
    MANUAL_ROWS,
    READING_QUIZ_PAIRS,
    _ensure_manual_tables,
)
from audit_api.learner_audit.infrastructure.assignment_source import _fetch_assignment_items


def _collect_import_candidates(cursor, aptem_id, month, learner):
    """Gather everything retrievable from Last_audit for one learner-month.

    Shared by the retrieve-modal listing (``import_candidates``) and the
    journal's month auto-import (``rows_auto_import``) so both always agree on
    what a month contains.  Returns a dict with ``attendance_source``,
    ``attendance``, ``activities`` and ``already_added``.  DatabaseError is
    left to the caller.
    """
    attendance_rows = None
    attendance_source = "kbc_attendance"
    try:
        attendance_rows = _source_attendance_rows(aptem_id)
    except Exception:
        attendance_rows = None
    if attendance_rows is None:
        attendance_source = "Last_audit-mirror"
        cursor.execute(
            f"""
            SELECT source_key, attendance_date, attendance_value,
                   attendance_status, module, lecture_name
            FROM {LEARNER_ATTENDANCE}
            WHERE aptem_id = %s
            ORDER BY attendance_date, source_key
            """,
            [aptem_id],
        )
        attendance_rows = _dict_rows(cursor)

    content_rows = []
    if learner.get("learner_id") is not None:
        cursor.execute(
            f"""
            SELECT DISTINCT ON (gl.group_id, a.activity_id)
                   gl.group_id, g.group_name, a.activity_id, a.title, a.activity_date,
                   lower(a.activity_type) AS activity_type,
                   a.quiz_id, a.quiz_questions, a.reading_type,
                   a.reading_iframe_url, a.reading_text_body,
                   {_duration_min_sql('a')} AS configured_duration_min,
                   r.status, r.video_completed, r.reading_viewed,
                   r.quiz_passed
            FROM {GROUP_LEARNERS} gl
            JOIN {GROUPS} g ON g.group_id = gl.group_id
            JOIN {GROUP_ACTIVITIES} ga ON ga.group_id = gl.group_id
            JOIN {ACTIVITIES} a ON a.activity_id = ga.activity_id
            LEFT JOIN {ACTIVITY_RESULTS} r
              ON r.group_id = gl.group_id
             AND r.activity_id = a.activity_id
             AND r.learner_id = gl.learner_id
            WHERE gl.learner_id = %s
              AND lower(a.activity_type) IN ('video', 'audio', 'reading+quiz')
            ORDER BY gl.group_id, a.activity_id, r.learner_id NULLS LAST
            """,
            [learner["learner_id"]],
        )
        content_rows = _dict_rows(cursor)

    _ensure_manual_tables(cursor)
    group_ids = sorted({int(row["group_id"]) for row in content_rows if row.get("group_id") is not None})
    pairs = []
    if group_ids:
        cursor.execute(
            f"SELECT id, group_id, reading_activity_id, quiz_activity_id FROM {READING_QUIZ_PAIRS} WHERE group_id = ANY(%s)",
            [group_ids],
        )
        pairs = _dict_rows(cursor)
    cursor.execute(
        f"""
        SELECT source_ref FROM {MANUAL_ROWS}
        WHERE aptem_id = %s AND month = %s
          AND deleted_at IS NULL AND source_ref IS NOT NULL
        """,
        [aptem_id, month],
    )
    already_added = sorted({row[0] for row in cursor.fetchall()})

    # The register sometimes records one session twice under different keys;
    # collapse duplicates (same date + lecture) into one candidate, keeping
    # the copy already on the report so it cannot be added a second time.
    already_added_set = set(already_added)

    def _attendance_priority(item):
        return (
            2 if item["source_ref"] in already_added_set else 0
        ) + (1 if item["attended"] else 0)

    attendance = []
    session_index = {}
    for row in attendance_rows:
        attendance_date = row.get("attendance_date")
        date_iso = attendance_date.isoformat() if attendance_date else None
        if not date_iso or not date_iso.startswith(month):
            continue
        attended = row.get("attendance_value") == 1 or str(
            row.get("attendance_status") or ""
        ).lower() in {"present", "attended", "attend"}
        title = row.get("lecture_name") or row.get("module") or "Attendance session"
        candidate = {
            "source_ref": f"att:{row['source_key']}",
            "category": "attendance",
            "title": title,
            "group_name": row.get("module") or "Attendance",
            "activity_date": date_iso,
            "attended": attended,
            "timestamp_label": "attended" if attended else "not attended",
        }
        session_key = (date_iso, " ".join(title.lower().split()))
        existing_at = session_index.get(session_key)
        if existing_at is None:
            session_index[session_key] = len(attendance)
            attendance.append(candidate)
        elif _attendance_priority(candidate) > _attendance_priority(attendance[existing_at]):
            attendance[existing_at] = candidate

    activities = []
    for row in content_rows:
        activity_date = row.get("activity_date")
        activities.append({
            "group_id": int(row["group_id"]),
            "group_name": row.get("group_name") or f"Group {row['group_id']}",
            "activity_id": int(row["activity_id"]),
            "source_ref": f"la:{int(row['group_id'])}:{int(row['activity_id'])}",
            "category": _activity_category(row),
            "title": row.get("title") or f"Activity {row['activity_id']}",
            "activity_date": activity_date.isoformat() if activity_date else None,
            "duration_minutes": _num(row.get("configured_duration_min")),
            "completion": {"state": "completed" if _is_completed(row) else "not_completed"},
        })

    # Replace explicitly linked rows with one selectable bundle. Multiple rows
    # sharing reading_activity_id are the members of one multi-item bundle;
    # legacy two-item pairs naturally remain a bundle with one member.
    by_key = {(item["group_id"], item["activity_id"]): item for item in activities}
    consumed = set()
    bundles = []
    stored_bundles = {}
    for pair in pairs:
        key = (int(pair["group_id"]), int(pair["reading_activity_id"]))
        stored_bundles.setdefault(key, []).append(int(pair["quiz_activity_id"]))
    for (group_id, anchor_id), member_ids in stored_bundles.items():
        activity_ids = [anchor_id, *sorted(set(member_ids))]
        members = [by_key.get((group_id, activity_id)) for activity_id in activity_ids]
        if any(member is None for member in members):
            continue
        members = [member for member in members if member is not None]
        consumed.update((group_id, activity_id) for activity_id in activity_ids)
        states = [member["completion"]["state"] for member in members]
        bundles.append({
            "source_ref": f"rq:{group_id}:" + ":".join(str(activity_id) for activity_id in activity_ids),
            "category": "reading+quiz",
            "title": " + ".join(member["title"] for member in members),
            "activity_date": max(filter(None, [member.get("activity_date") for member in members]), default=None),
            "duration_minutes": None,
            "completion": {"state": "completed" if all(state == "completed" for state in states) else "not_completed"},
            "group_id": group_id,
            "group_name": members[0].get("group_name") or f"Group {group_id}",
            "activity_id": anchor_id,
            "pair": {"anchor_activity_id": anchor_id, "activity_ids": activity_ids,
                     "titles": [member["title"] for member in members]},
        })
    activities = [item for item in activities if (item["group_id"], item["activity_id"]) not in consumed] + bundles

    # EVERY Aptem assignment dated in the month — whatever its status — with
    # the source's own planned hours and evidenced OTJH time, so the employee
    # can retrieve any of them (auto-import still files only completed ones).
    assignments = []
    try:
        for item in _fetch_assignment_items(aptem_id, include_evidence=False):
            date_iso = str(item.get("relevant_date") or "")[:10]
            if not date_iso.startswith(month):
                continue
            source_id = str(item.get("source_id") or "").strip()
            if not source_id:
                continue
            status = str(item.get("status") or "").strip() or "Unknown"
            assignments.append({
                "source_ref": f"asg:{source_id}",
                "category": "assignment",
                "title": str(item.get("activity_name") or "Assignment")[:500],
                "group_name": str(item.get("type") or "Assignment"),
                "activity_date": date_iso or None,
                "planned_hours": _clamped_hours(item.get("planned_hours")),
                "actual_hours": _clamped_hours(item.get("actual_hours")),
                "status": status,
                "completion": {"state": "completed" if status.lower() == "completed" else "not_completed"},
            })
    except Exception:
        assignments = []

    return {
        "attendance_source": attendance_source,
        "attendance": attendance,
        "activities": activities,
        "assignments": assignments,
        "already_added": already_added,
    }


def _assignment_import_values(aptem_id, month):
    """EVERY Aptem assignment dated inside the month — whatever its status —
    shaped as manual-row create values. Dates follow the audit workspace's
    ``relevant_date`` (due → submission → completed) so both screens bucket an
    assignment into the same month; hours come from the source (planned hours
    and the evidenced OTJH minutes), the source status lands in
    ``completion_note`` and the real submission clock time in
    ``activity_time``."""
    values = []
    for item in _fetch_assignment_items(aptem_id, include_evidence=False):
        date_iso = str(item.get("relevant_date") or "")[:10]
        if not date_iso.startswith(month):
            continue
        source_id = str(item.get("source_id") or "").strip()
        if not source_id:
            continue
        status = _readable_status(item.get("status"))
        values.append({
            "month": month,
            "category": "assignment",
            "source_ref": f"asg:{source_id}",
            "group_id": None,
            "activity_id": None,
            "title": _valid_title(item.get("activity_name") or "Assignment"),
            "activity_date": _valid_date(date_iso),
            "activity_time": _submission_time(item),
            "planned_hours": _clamped_hours(item.get("planned_hours")),
            "actual_hours": _clamped_hours(item.get("actual_hours")),
            "timestamp_label": "input",
            "completion_note": status,
            "accepted": True,
        })
    return values
