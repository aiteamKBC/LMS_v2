"""Who appears on an activity's ledger and in its sources, and the paired reading part.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
import re

from audit_api.last_audit_ledger_views import (
    ACTIVITIES,
    ACTIVITY_RESULTS,
    GROUP_LEARNERS,
    LEARNERS,
    LEARNER_ATTENDANCE,
    _activity_content_url,
    _dict_rows,
    _is_completed,
)
from audit_api.manual_ledger.domain.row_payloads import _row_payload
from audit_api.manual_ledger.infrastructure.ledger_documents import _documents_by_row
from audit_api.manual_ledger.infrastructure.ledger_tables import GROUP_ACTIVITIES, MANUAL_ROWS


def _ledger_participants(cursor, condition, params):
    cursor.execute(
        f"""
        SELECT m.id, m.aptem_id, m.learner_id, m.month, m.category,
               m.source_ref, m.group_id, m.activity_id, m.title,
               m.activity_date, m.planned_hours, m.actual_hours,
               m.timestamp_label, m.completion_note, m.accepted,
               m.created_by, m.updated_by, m.created_at, m.updated_at,
               l.learner_name
        FROM {MANUAL_ROWS} m
        LEFT JOIN {LEARNERS} l ON l.aptem_id = m.aptem_id
        WHERE m.deleted_at IS NULL AND {condition}
        ORDER BY lower(COALESCE(l.learner_name, '')), m.aptem_id, m.month
        """,
        params,
    )
    row_data = _dict_rows(cursor)
    documents = _documents_by_row(
        cursor, [int(row["id"]) for row in row_data if row["category"] == "assignment"],
    )
    participants = []
    for row in row_data:
        payload = _row_payload(row, documents.get(int(row["id"])))
        payload["learner_name"] = row.get("learner_name") or f"Aptem learner {row['aptem_id']}"
        participants.append(payload)
    return participants


def _attendance_source_participants(cursor, session_key):
    """Everyone the register recorded for this session — attended AND absent —
    deduped per learner (duplicate register keys collapse, attended wins)."""
    cursor.execute(
        f"""
        SELECT la.aptem_id, la.attendance_value, la.attendance_status,
               l.learner_name
        FROM {LEARNER_ATTENDANCE} la
        LEFT JOIN {LEARNERS} l ON l.aptem_id = la.aptem_id
        WHERE substring(la.source_key from position('_' in la.source_key) + 1) = %s
        ORDER BY lower(COALESCE(l.learner_name, '')), la.aptem_id
        """,
        [session_key],
    )
    by_aptem = {}
    for row in _dict_rows(cursor):
        aptem_id = int(row["aptem_id"]) if row.get("aptem_id") is not None else None
        attended = row.get("attendance_value") == 1 or str(
            row.get("attendance_status") or ""
        ).lower() in {"present", "attended", "attend"}
        current = by_aptem.get(aptem_id)
        if current and (current["status"] == "attended" or not attended):
            continue
        by_aptem[aptem_id] = {
            "aptem_id": aptem_id,
            "learner_name": row.get("learner_name") or f"Aptem learner {aptem_id}",
            "status": "attended" if attended else "absent",
        }
    return list(by_aptem.values())


def _activity_source_participants(cursor, activity_id):
    """Every learner whose LMS group carries this activity, with their own
    completion state from ``activity_results``."""
    cursor.execute(
        f"""
        SELECT DISTINCT ON (gl.learner_id)
               gl.learner_id, l.aptem_id, l.learner_name,
               r.learner_id AS result_learner_id,
               r.status, r.video_completed, r.reading_viewed, r.quiz_passed
        FROM {GROUP_ACTIVITIES} ga
        JOIN {GROUP_LEARNERS} gl ON gl.group_id = ga.group_id
        LEFT JOIN {LEARNERS} l ON l.learner_id = gl.learner_id
        LEFT JOIN {ACTIVITY_RESULTS} r
          ON r.group_id = gl.group_id
         AND r.activity_id = ga.activity_id
         AND r.learner_id = gl.learner_id
        WHERE ga.activity_id = %s
        ORDER BY gl.learner_id, r.learner_id NULLS LAST
        """,
        [activity_id],
    )
    participants = []
    for row in _dict_rows(cursor):
        if row.get("result_learner_id") is None:
            status = "no_record"
        else:
            status = "completed" if _is_completed(row) else "not_completed"
        aptem_id = int(row["aptem_id"]) if row.get("aptem_id") is not None else None
        participants.append({
            "aptem_id": aptem_id,
            "learner_name": row.get("learner_name") or f"LMS learner {row['learner_id']}",
            "status": status,
        })
    participants.sort(key=lambda item: item["learner_name"].lower())
    return participants


def _companion_reading_part(cursor, group_id, activity_id, quiz_title):
    """The ONE reading sibling for a quiz-only activity: "P1 Q1: …" carries
    just the quiz (raw->reading is null at the source) — the lesson's P1 PDF
    lives in the P1-PPT / P1-TB activity right above it in the same group.
    Walk backwards from the quiz's position, stop at the previous lesson
    (another quiz or a different P-number), and return the best match:
    PPT slides first, textbook otherwise."""
    match = re.search(r"\bQ\s*-?\s*(\d+)", str(quiz_title or ""), re.I)
    if not match:
        return None
    number = int(match.group(1))
    if group_id is None:
        cursor.execute(
            f"SELECT group_id FROM {GROUP_ACTIVITIES} WHERE activity_id = %s ORDER BY group_id LIMIT 1",
            [activity_id],
        )
        found = cursor.fetchone()
        if not found:
            return None
        group_id = int(found[0])
    # Only the curriculum window right above the quiz — a lesson holds ~6-8
    # materials. A full-group scan (265 rows WITH their text bodies) took
    # ~5s per page load; this window runs in ~0.2s.
    cursor.execute(
        f"""
        WITH me AS (
            SELECT position FROM {GROUP_ACTIVITIES}
            WHERE group_id = %s AND activity_id = %s
        )
        SELECT a.activity_id, a.title, a.video_iframe_url, a.reading_type,
               a.reading_iframe_url,
               (a.reading_text_body IS NOT NULL AND length(a.reading_text_body) > 0) AS has_text
        FROM {GROUP_ACTIVITIES} ga
        JOIN {ACTIVITIES} a ON a.activity_id = ga.activity_id, me
        WHERE ga.group_id = %s
          AND ga.position < me.position AND ga.position >= me.position - 12
        ORDER BY ga.position DESC, a.activity_id
        """,
        [group_id, activity_id, group_id],
    )
    rows = _dict_rows(cursor)  # nearest sibling first
    # "P1-PPT-…", "TB-P1-…" and "P 1 …" all count as lesson-1 readings.
    same_number = re.compile(rf"^\s*(?:[A-Za-z]{{1,4}}-)?P\s*-?\s*{number}\b", re.I)
    any_p = re.compile(r"^\s*(?:[A-Za-z]{1,4}-)?P\s*-?\s*(\d+)\b", re.I)
    any_q = re.compile(r"^\s*(?:[A-Za-z]{1,4}-)?Q\s*-?\s*\d", re.I)
    candidates = []
    for row in rows:
        title = str(row.get("title") or "")
        p_match = any_p.match(title)
        if any_q.match(title) or (p_match and int(p_match.group(1)) != number):
            break  # crossed into the previous lesson
        if not same_number.match(title):
            continue
        if not row.get("reading_iframe_url") and not row.get("has_text"):
            continue  # video/audio siblings keep their own ledger rows
        candidates.append(row)
    if not candidates:
        return None
    best = next((row for row in candidates if "ppt" in str(row.get("title") or "").lower()), candidates[0])
    content_url = _activity_content_url(
        best.get("video_iframe_url"),
        best.get("reading_iframe_url"),
        best.get("reading_type"),
    )
    text_body = None
    if not content_url and best.get("has_text"):
        # Text bodies are heavy — fetch only the one that will render.
        cursor.execute(
            f"SELECT reading_text_body FROM {ACTIVITIES} WHERE activity_id = %s",
            [int(best["activity_id"])],
        )
        fetched = cursor.fetchone()
        text_body = fetched[0] if fetched else None
    return {
        "activity_id": int(best["activity_id"]),
        "title": str(best.get("title") or ""),
        "content_url": content_url,
        "reading_text_body": text_body,
        "reading_type": best.get("reading_type"),
        "quiz": None,
    }
