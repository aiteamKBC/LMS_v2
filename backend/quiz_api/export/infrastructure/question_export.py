"""The live questions of a quiz, in export order.

Moved from quiz_api/views.py unchanged.
"""
from quiz_api.models import QuizQuestion


def _export_questions(quiz):
    return (
        QuizQuestion.objects
        .filter(quiz_id=quiz.id, is_archived=False)
        .prefetch_related("answers")
        .order_by("sort_order", "id")
    )
