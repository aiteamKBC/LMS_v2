"""JSON payloads of the ledger contract: quiz attempts, attendance rows and activity rows.

Moved from audit_api/last_audit_ledger_views.py unchanged.
"""
from audit_api.last_audit_ledger_views import _has_quiz, _has_reading, _is_completed, _json_list
from audit_api.mirror_ledger.domain.ledger_values import (
    _activity_category,
    _activity_content_url,
    _activity_ref,
    _attendance_ref,
    _hours,
    _string_list,
)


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
        "learner_name": row.get("learner_name") or f"Aptem learner {row['aptem_id']}",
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
        "source": "Last_audit",
    }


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
        "source": "Last_audit",
    }
