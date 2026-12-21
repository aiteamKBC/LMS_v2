"""Write imported questions and their answers; store inline images first.

Moved from quiz_api/views.py unchanged.
"""
from quiz_api.models import QuizAnswer, QuizQuestion
from quiz_api.question_images import store_question_image, stored_answer_text


def _store_question_images(questions):
    """Store inline question/answer images as files before any row is written.

    Questions here use the intake shape (``image_url``, answers with ``text``).
    Raises ValueError when a picture cannot be stored; nothing is kept inline.
    """
    for question in questions:
        question["image_url"] = store_question_image(question.get("image_url", ""))
        for answer in question.get("answers", []):
            answer["text"] = stored_answer_text(answer["text"])
    return questions


def _save_questions(quiz, questions):
    for index, question in enumerate(questions):
        question_record = QuizQuestion.objects.create(
            quiz=quiz,
            question_text=question["text"],
            image_url=question.get("image_url", ""),
            question_type=question.get("question_type", quiz.default_question_type),
            points=max(int(question.get("points") or 1), 1),
            explanation=question.get("explanation", ""),
            sort_order=index,
        )
        for answer in question.get("answers", []):
            QuizAnswer.objects.create(
                question=question_record,
                answer_text=answer["text"],
                is_correct=answer["is_correct"],
                sort_order=answer["sort_order"],
            )
