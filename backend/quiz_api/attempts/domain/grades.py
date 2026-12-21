"""Grades, ordering and answer labels for a learner's quiz attempts; no I/O.

Moved from quiz_api/views.py unchanged.
"""
import re


def _parse_grade_percent(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value) * 100, 1) if 0 <= float(value) <= 1 else round(float(value), 1)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None


def _format_grade(value):
    percent = _parse_grade_percent(value)
    if percent is None:
        return ""
    return f"{int(percent) if percent == int(percent) else percent}%"


def _attempt_sort_key(attempt):
    submitted_at = str(attempt.get("submittedAt") or "")
    try:
        attempt_number = int(attempt.get("attempt") or 0)
    except (TypeError, ValueError):
        attempt_number = 0
    return submitted_at, attempt_number


def _answer_label(answer_id, answer_lookup):
    if answer_id is None:
        return None
    if isinstance(answer_id, list):
        labels = [_answer_label(item, answer_lookup) for item in answer_id]
        return ", ".join(label for label in labels if label) or None
    try:
        key = int(answer_id)
    except (TypeError, ValueError):
        return str(answer_id)
    return answer_lookup.get(key) or str(answer_id)


def _serialize_attempt_for_student(attempt, question_lookup, answer_lookup):
    from quiz_api.result_snapshots import resolve_question_result

    questions = []
    for index, question in enumerate(attempt.get("questions") or [], start=1):
        question_id = question.get("questionId") or question.get("id")
        try:
            question_id = int(question_id)
        except (TypeError, ValueError):
            pass
        resolved = resolve_question_result(question, question_lookup.get(question_id), answer_lookup)
        questions.append({
            "number": index, "text": resolved["questionText"],
            "imageUrl": resolved["imageUrl"], "type": resolved["type"],
            "chosenAnswer": resolved["chosenText"], "correctAnswer": resolved["correctText"],
            "correct": resolved["correct"], "earned": resolved["earned"],
            "possible": resolved["possible"],
        })

    grade_percent = _parse_grade_percent(attempt.get("grade"))
    achieved_score = attempt.get("achievedScore")
    total_score = attempt.get("totalScore")
    score = attempt.get("Score")
    if not score and achieved_score is not None and total_score is not None:
        score = f"{achieved_score}/{total_score}"

    return {
        "attempt": attempt.get("attempt"),
        "grade": attempt.get("grade") if isinstance(attempt.get("grade"), str) and "%" in attempt.get("grade") else _format_grade(attempt.get("grade")),
        "gradePercent": grade_percent,
        "score": score or "",
        "passed": bool(attempt.get("passed")),
        "submittedAt": attempt.get("submittedAt") or "",
        "startedAt": attempt.get("startedAt") or "",
        "timeTaken": attempt.get("timeTaken") or "",
        "reportedTime": attempt.get("reportedTime") or "",
        "week": attempt.get("week") or "",
        "module": attempt.get("module") or "",
        "feedback": attempt.get("feedback") or "",
        "ksbs": attempt.get("ksbs") if isinstance(attempt.get("ksbs"), list) else [],
        "questions": questions,
    }
