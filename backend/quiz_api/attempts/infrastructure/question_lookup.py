"""Question and answer text for a quiz, keyed by id, to label stored attempts.

Moved from quiz_api/views.py unchanged.
"""
from quiz_api.models import QuizQuestion


def _quiz_question_lookup(quiz_id):
    questions = QuizQuestion.objects.filter(quiz_id=quiz_id).prefetch_related("answers")
    question_lookup = {}
    answer_lookup = {}
    for question in questions:
        question_lookup[question.id] = {
            "text": question.question_text,
            "imageUrl": question.image_url,
            "type": question.question_type,
            "possible": question.points,
        }
        for answer in question.answers.all():
            answer_lookup[answer.id] = answer.answer_text
    return question_lookup, answer_lookup
