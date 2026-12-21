"""Staff view of every learner's attempts at one quiz.

Moved from quiz_api/views.py unchanged; views re-exports it.
"""
from django.db import DatabaseError
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_http_methods
from learner_api.models import LearnerProfile
from quiz_api.attempts.domain.grades import _attempt_sort_key, _serialize_attempt_for_student
from quiz_api.attempts.infrastructure.question_lookup import _quiz_question_lookup
from quiz_api.models import QuizPackage
from quiz_api.quiz_payloads import serialize_quiz as _serialize_quiz


@require_http_methods(["GET"])
def quiz_students(request, pk):
    try:
        quiz = QuizPackage.objects.get(pk=pk)
    except QuizPackage.DoesNotExist:
        raise Http404("Quiz not found")

    try:
        question_lookup, answer_lookup = _quiz_question_lookup(pk)
        active_users = LearnerProfile.objects.filter(
            lifecycle_status="active"
        ).prefetch_related(
            "progress_entries__ksb_links",
            "progress_entries__quiz_answers__correct_answers",
            "progress_entries__quiz_answers__chosen_answers",
        )
        students = []
        all_grade_percents = []
        for learner in active_users:
            history = learner.training_plan_progress if isinstance(learner.training_plan_progress, list) else []
            quiz_attempts = [
                attempt for attempt in history
                if attempt.get("kind") == "quiz" and str(attempt.get("quizId")) == str(pk)
            ]
            if not quiz_attempts:
                continue

            serialized_attempts = [
                _serialize_attempt_for_student(attempt, question_lookup, answer_lookup)
                for attempt in sorted(quiz_attempts, key=_attempt_sort_key, reverse=True)
            ]
            latest_attempt = serialized_attempts[0]
            best_grade = max(
                (attempt["gradePercent"] for attempt in serialized_attempts if attempt["gradePercent"] is not None),
                default=None,
            )
            if best_grade is not None:
                all_grade_percents.append(best_grade)

            students.append({
                "id": learner.id,
                "name": learner.username or learner.email or f"Learner {learner.id}",
                "email": learner.email or "",
                "programme": learner.programme or "",
                "cohort": learner.cohort or "",
                "group": learner.group or "",
                "attemptCount": len(serialized_attempts),
                "bestGrade": best_grade,
                "latestAttempt": latest_attempt,
                "attempts": serialized_attempts,
            })
    except DatabaseError as exc:
        return JsonResponse({"error": f"Database error: {exc}"}, status=502)

    students.sort(key=lambda item: (item["latestAttempt"].get("submittedAt") or "", item["name"]), reverse=True)
    passed_count = sum(1 for student in students if any(attempt.get("passed") for attempt in student["attempts"]))
    average_best = round(sum(all_grade_percents) / len(all_grade_percents), 1) if all_grade_percents else None

    return JsonResponse({
        "quiz": _serialize_quiz(quiz),
        "summary": {
            "students": len(students),
            "attempts": sum(student["attemptCount"] for student in students),
            "passed": passed_count,
            "averageBest": average_best,
        },
        "students": students,
    })
