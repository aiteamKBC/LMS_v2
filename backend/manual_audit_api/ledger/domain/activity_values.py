"""Classify activities, merge reading/quiz rows and shape activity, attendance and quiz-attempt payloads; no I/O.

Moved from manual_audit_api/ledger_views.py unchanged.
"""
import re

from manual_audit_api.common import normalize_lms_category
from manual_audit_api.ledger.domain.value_parsing import _hours, _json_list, _string_list
from manual_audit_api.plan_projection import activity_content_url


# Shared with the plan projection so identical catalogue materials render
# identically whether the row is a mirror row or a plan row.
_activity_content_url = activity_content_url


def _quiz_attempt_payload(row, component_id):
    """Merge the shared quiz definition with one learner's graded answers."""
    questions = _json_list(row.get("quiz_questions"))
    answers = _json_list(row.get("quiz_answers"))
    is_quiz = row.get("quiz_id") is not None or bool(questions)
    base = {
        "component_id": str(component_id),
        "source_activity_id": int(row["activity_id"]),
        "aptem_id": int(row["aptem_id"]),
        "is_quiz": is_quiz,
    }
    if not is_quiz:
        return {**base, "state": "not_quiz", "attempt": None}

    attempted = bool(
        row.get("quiz_attempted")
        or row.get("quiz_attempt_number")
        or answers
    )
    if not attempted:
        return {**base, "state": "not_attempted", "attempt": None}

    answers_by_question = {
        str(answer.get("question_id")): answer
        for answer in answers
        if isinstance(answer, dict) and answer.get("question_id") is not None
    }
    source_questions = questions or answers
    normalized_questions = []
    for index, question in enumerate(source_questions, start=1):
        if not isinstance(question, dict):
            continue
        question_id = question.get("question_id")
        answer = answers_by_question.get(str(question_id), {})
        correct_answers = _string_list(answer.get("correct_answer"))
        learner_answers = _string_list(answer.get("learner_answer"))
        options = _json_list(question.get("options"))
        if not options:
            # Some historical attempts retain the graded answer body but no
            # option list. Preserve the visible selected/correct values.
            option_values = list(dict.fromkeys(correct_answers + learner_answers))
            options = [{"option_body": value, "option_order": order}
                       for order, value in enumerate(option_values, start=1)]
        normalized_options = []
        for option_index, option in enumerate(options, start=1):
            if not isinstance(option, dict):
                continue
            option_text = str(option.get("option_body") or option.get("option_text") or "")
            normalized_options.append({
                "option_text": option_text,
                "option_order": option.get("option_order") or option_index,
                "is_correct": option_text in correct_answers,
                "is_selected": option_text in learner_answers,
            })
        is_correct = answer.get("is_correct")
        if not isinstance(is_correct, bool):
            is_correct = bool(learner_answers) and set(learner_answers) == set(correct_answers)
        normalized_questions.append({
            "question_id": int(question_id) if question_id is not None else index,
            "question_order": question.get("question_order") or index,
            "question_text": (
                question.get("question_body")
                or answer.get("question_body")
                or f"Question {index}"
            ),
            "question_type": question.get("question_type") or answer.get("question_type") or "",
            "is_correct": is_correct,
            "answer_options": normalized_options,
            "correct_answers": correct_answers,
            "learner_selected_answers": learner_answers,
        })

    passed = row.get("quiz_passed") is True
    return {
        **base,
        "state": "attempted",
        "attempt": {
            "title": row.get("title") or f"Quiz {row['activity_id']}",
            "status": "passed" if passed else "failed",
            "score": float(row["quiz_score"]) if row.get("quiz_score") is not None else None,
            "maximum_score": (
                float(row["quiz_maximum_score"])
                if row.get("quiz_maximum_score") is not None else None
            ),
            "attempt_number": int(row["quiz_attempt_number"] or 0),
            "quiz_body": {
                "description": row.get("quiz_body"),
                "questions": normalized_questions,
            },
        },
    }


def _category(activity_type):
    value = (activity_type or "activity").strip()
    return "reading+quiz" if value.lower() == "reading+quiz" else value.lower()


def _has_quiz(row):
    return row.get("quiz_id") is not None or bool(_json_list(row.get("quiz_questions")))


def _has_reading(row):
    return bool(
        row.get("reading_iframe_url")
        or row.get("reading_text_body")
        or row.get("reading_type")
    )


def _activity_category(row):
    category = normalize_lms_category(row.get("activity_type"), row.get("title"))
    if category != "reading+quiz":
        return category
    has_reading = _has_reading(row)
    has_quiz = _has_quiz(row)
    if has_reading and has_quiz:
        return "reading+quiz"
    if has_reading:
        return "reading"
    if has_quiz:
        return "quiz"
    return category


def _is_completed(row):
    if str(row.get("status") or "").strip().lower() == "completed":
        return True
    if row.get("video_completed"):
        return True
    if _has_quiz(row):
        quiz_completed = row.get("quiz_passed") is True
        return bool(quiz_completed and (not _has_reading(row) or row.get("reading_viewed")))
    if _has_reading(row):
        return row.get("reading_viewed") is True
    return False


def _activity_ref(group_id, activity_id):
    return f"la:{group_id}:{activity_id}"


def _merge_title_key(value):
    """Normalise an activity title for reading↔quiz pairing.

    LMS imports sometimes model one learning activity as a reading-only
    catalogue row plus a quiz-only catalogue row sharing the same title STEM.
    Real catalogue patterns (inspected live): quizzes carry a numbering
    prefix — "Q2-What is Project?", "Q1: Project Context" — while readings
    carry "Additional Reading:" / "Optional Reading:" prefixes. Lowercase,
    collapse every non-alphanumeric run, then strip those marker prefixes and
    a trailing "reading"/"quiz" word so both halves reduce to the same stem.
    """
    text = re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()
    text = re.sub(r"^(?:q(?:uiz)?\s*\d*|(?:additional|optional)\s+reading|reading)\b\s*", "", text)
    text = re.sub(r"\s*\b(?:reading|quiz)$", "", text)
    return text.strip()


def merge_reading_quiz_rows(items, protected_ids=frozenset()):
    """Collapse reading-only + quiz-only halves of one activity into one row.

    Pairs LMS mirror rows (``la:`` ids) whose categories are ``reading`` and
    ``quiz`` when they share the same learner, group, month, and normalised
    title. The merged row keeps the READING row's identity (id, date), takes
    the quiz fields from the quiz half, and SUMS the hours — each half carries
    its own OTJH allocation, so the sum preserves ``actual_total`` exactly.
    Rows whose id is in ``protected_ids`` (touched by an auditor overlay) are
    never merged, so client-side overlay merges keep pointing at a live row.
    Runs at read time — future imports flow through it with no backfill.
    """
    def pair_key(item):
        return (item["learner_id"], item.get("group_id"), item["month"], _merge_title_key(item["activity"]))

    def mergeable(item, category):
        return (
            item["category"] == category
            and str(item["activity_id"]).startswith("la:")
            and str(item["activity_id"]) not in protected_ids
            and _merge_title_key(item["activity"])
        )

    quiz_pool = {}
    for index, item in enumerate(items):
        if mergeable(item, "quiz"):
            quiz_pool.setdefault(pair_key(item), []).append(index)

    # Pass 1 — decide the pairs up front. Deciding while emitting would let a
    # quiz half that appears EARLIER in the list slip into the output before
    # its reading partner claims it (list order is arbitrary at this point).
    quiz_owner = {}
    for index, item in enumerate(items):
        if not mergeable(item, "reading"):
            continue
        candidates = quiz_pool.get(pair_key(item)) or []
        quiz_index = next((candidate for candidate in candidates if candidate not in quiz_owner and candidate != index), None)
        if quiz_index is not None:
            quiz_owner[quiz_index] = index
    if not quiz_owner:
        return items
    reading_partner = {reading_index: quiz_index for quiz_index, reading_index in quiz_owner.items()}

    # Pass 2 — emit: drop consumed quiz halves, upgrade their reading halves.
    out = []
    for index, item in enumerate(items):
        if index in quiz_owner:
            continue
        quiz_index = reading_partner.get(index)
        if quiz_index is None:
            out.append(item)
            continue
        quiz = items[quiz_index]
        merged = dict(item)
        merged["category"] = "reading+quiz"
        merged["planned"] = round(float(item.get("planned") or 0) + float(quiz.get("planned") or 0), 2)
        merged["actual"] = round(float(item.get("actual") or 0) + float(quiz.get("actual") or 0), 2)
        seconds = [value for value in (item.get("mapped_seconds"), quiz.get("mapped_seconds")) if value is not None]
        merged["mapped_seconds"] = sum(seconds) if seconds else None
        merged["hours_mapped"] = bool(item.get("hours_mapped") or quiz.get("hours_mapped"))
        merged["has_reading"] = True
        merged["has_quiz"] = True
        merged["completed"] = bool(item.get("completed")) or bool(quiz.get("completed"))
        merged["reporting_method"] = item.get("reporting_method") or quiz.get("reporting_method")
        merged["timestamp_display"] = item.get("timestamp_display") or quiz.get("timestamp_display") or ""
        merged["activity_subtitle"] = item.get("activity_subtitle") or quiz.get("activity_subtitle")
        merged["iframe_url"] = item.get("iframe_url") or quiz.get("iframe_url")
        merged["created_at"] = min(
            (value for value in (item.get("created_at"), quiz.get("created_at")) if value),
            default=None,
        )
        for key in ("quiz_attempted", "quiz_passed", "quiz_score", "quiz_maximum_score"):
            if merged.get(key) is None:
                merged[key] = quiz.get(key)
        # Keep both source ids so the quiz half remains traceable.
        merged["merged_source_activity_ids"] = [item.get("source_activity_id"), quiz.get("source_activity_id")]
        out.append(merged)
    return out


def _attendance_ref(source_key):
    return f"att:{source_key}"


def _attendance_payload(row):
    activity_hours = row.get("activity_hours")
    activity_date = row.get("attendance_date")
    attended = row.get("attendance_value") == 1 or str(row.get("attendance_status") or "").lower() in {
        "present", "attended", "attend",
    }
    return {
        "activity_id": _attendance_ref(row["source_key"]),
        "source_activity_id": row["source_key"],
        "group_id": None,
        "group_name": row.get("module"),
        "learner_id": int(row["aptem_id"]),
        "lms_learner_id": int(row["learner_id"]) if row.get("learner_id") is not None else None,
        "learner_name": row.get("learner_name") or f"Learner {row['aptem_id']}",
        "date": activity_date.isoformat() if activity_date else None,
        "month": activity_date.strftime("%Y-%m") if activity_date else "",
        "month_label": activity_date.strftime("%B %Y") if activity_date else "Not dated",
        "category": "attendance",
        # The requested lecture_name is the display title. Module remains as
        # supporting context rather than replacing the source lecture name.
        "activity": row.get("lecture_name") or row.get("module") or "Attendance session",
        "activity_subtitle": row.get("module") or row.get("attendance_status"),
        "planned": None,
        "actual": float(activity_hours) if activity_hours is not None else 0.0,
        "mapped_seconds": int(round(float(activity_hours) * 3600)) if activity_hours is not None else None,
        "hours_mapped": activity_hours is not None,
        "timestamp_from": None,
        "timestamp_to": None,
        "timestamp_display": "attended" if attended else "not attended",
        "status": row.get("attendance_status") or ("Present" if attended else "Absent"),
        "completed": attended,
        "video_started": None,
        "video_completed": None,
        "reading_viewed": None,
        "quiz_attempted": None,
        "quiz_passed": None,
        "quiz_score": None,
        "quiz_maximum_score": None,
        "configured_duration_minutes": None,
        "ksbs": None,
        "iframe_url": None,
        "created_at": (
            row["source_created_at"].isoformat() if row.get("source_created_at")
            else row["synced_at"].isoformat() if row.get("synced_at")
            else None
        ),
        "source": "Manual_audit",
    }


def _parse_activity_ref(value):
    """Return ``(group_id, activity_id)``; group is optional for numeric IDs."""
    raw = str(value or "").strip()
    if raw.startswith("la:"):
        parts = raw.split(":")
        if len(parts) != 3:
            raise ValueError("invalid Manual_audit activity reference")
        return int(parts[1]), int(parts[2])
    return None, int(raw)


def _activity_payload(row):
    mapped_seconds = row.get("mapped_seconds")
    if mapped_seconds is None and row.get("mapped_hours") is not None:
        mapped_seconds = int(round(float(row["mapped_hours"]) * 3600))
    # OTJH pipeline values (from activity_planned_hours / activity_actual_hours)
    # take precedence over the reserved mapped_* columns when the join supplied
    # them. Absent (other callers) -> fall back to the previous behaviour.
    otjh_planned = row.get("otjh_planned")
    otjh_actual = row.get("otjh_actual")
    otjh_from = row.get("otjh_from")
    otjh_to = row.get("otjh_to")
    if otjh_actual is not None:
        actual_hours = float(otjh_actual)
        hours_mapped = True
    else:
        hours_mapped = mapped_seconds is not None
        actual_hours = _hours(mapped_seconds) if hours_mapped else 0.0
    group_id = int(row["group_id"])
    activity_id = int(row["activity_id"])
    activity_date = row.get("activity_date")
    activity_date_iso = activity_date.isoformat() if activity_date else None
    return {
        "activity_id": _activity_ref(group_id, activity_id),
        "source_activity_id": activity_id,
        "group_id": group_id,
        "group_name": row.get("group_name"),
        "learner_id": int(row["aptem_id"]),
        "lms_learner_id": int(row["learner_id"]),
        "learner_name": row.get("learner_name") or f"Learner {row['learner_id']}",
        "date": activity_date_iso,
        "month": activity_date.strftime("%Y-%m") if activity_date else "",
        "month_label": activity_date.strftime("%B %Y") if activity_date else "Not dated",
        "category": _activity_category(row),
        "activity": row.get("title") or f"Activity {activity_id}",
        "activity_subtitle": row.get("status"),
        "planned": float(otjh_planned) if otjh_planned is not None else 0.0,
        "actual": actual_hours,
        "mapped_seconds": mapped_seconds,
        "hours_mapped": hours_mapped,
        "reporting_method": row.get("otjh_method"),
        "timestamp_from": otjh_from.strftime("%H:%M:%S") if otjh_from else None,
        "timestamp_to": otjh_to.strftime("%H:%M:%S") if otjh_to else None,
        "timestamp_display": row.get("otjh_timestamp") or "",
        "status": row.get("status"),
        "completed": _is_completed(row),
        "video_started": row.get("video_started"),
        "video_completed": row.get("video_completed"),
        "reading_viewed": row.get("reading_viewed"),
        "quiz_attempted": row.get("quiz_attempted"),
        "quiz_passed": row.get("quiz_passed"),
        "quiz_score": float(row["quiz_score"]) if row.get("quiz_score") is not None else None,
        "quiz_maximum_score": (
            float(row["quiz_maximum_score"])
            if row.get("quiz_maximum_score") is not None else None
        ),
        "has_reading": _has_reading(row),
        "has_quiz": _has_quiz(row),
        "configured_duration_minutes": (
            float(row["configured_duration_min"])
            if row.get("configured_duration_min") is not None else None
        ),
        "ksbs": None,
        "iframe_url": _activity_content_url(
            row.get("video_iframe_url"),
            row.get("reading_iframe_url"),
            row.get("reading_type"),
            row.get("audio_iframe_url"),
        ),
        # When the catalogue row was first synced into the mirror — the closest
        # thing an LMS import has to "when was this activity added".
        "created_at": row["first_seen"].isoformat() if row.get("first_seen") else None,
        "source": "Manual_audit",
    }


def _grouped(participants):
    """Nest participants under their cohort so the UI can show them grouped."""
    buckets, order = {}, []
    for p in participants:
        key = (p.get("group_id"), p.get("group_name"))
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(p)
    return [{"group_id": k[0], "group_name": k[1],
             "participant_count": len(buckets[k]), "participants": buckets[k]}
            for k in order]


# --- attendance sheet (one live session, every assigned learner) ------------
#
# An attendance ``source_key`` is ``"{aptem_id}_{YYYY-MM-DD}_{lecture_slug}"``.
# Dropping the leading learner id leaves the SESSION identity shared by every
# learner assigned to that lecture on that date — attended or not. That suffix
# is the join key for the "attendance sheet": one row per learner, each marked
# attended/absent from ``attendance_value``.

def _session_key(source_key):
    """Return the session identity (``source_key`` minus the leading learner id),
    i.e. ``"{date}_{lecture_slug}"``, or ``None`` if the key is not composite."""
    raw = str(source_key or "").strip()
    if raw.startswith("att:"):
        raw = raw[len("att:"):]
    if "_" not in raw:
        return None
    return raw.split("_", 1)[1]


def _attendance_sheet_payload(rows, session_key):
    """Build the roster response from raw ``learner_attendance`` rows.

    Kept separate from the view (and DB) so it is unit-testable the same way
    ``_attendance_payload`` is. ``rows`` all share one ``session_key``."""
    attendees = [_attendance_payload(row) for row in rows]
    attended = sum(1 for row in rows if row.get("attendance_value") == 1)
    first = rows[0] if rows else {}
    session_date = first.get("attendance_date")
    return {
        "session": {
            "session_key": session_key,
            "date": session_date.isoformat() if session_date else None,
            "lecture_name": first.get("lecture_name") or first.get("module"),
            "module": first.get("module"),
        },
        "items": attendees,
        "total": len(attendees),
        "counts": {
            "assigned": len(attendees),
            "attended": attended,
            "absent": len(attendees) - attended,
        },
        "planned_total": 0.0,
        "actual_total": round(sum(item["actual"] or 0 for item in attendees), 2),
        "limit": len(attendees),
        "offset": 0,
    }
