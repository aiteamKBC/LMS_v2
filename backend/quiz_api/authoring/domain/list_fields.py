"""Quiz picker fields and the default question type of an imported set; no I/O.

Moved from quiz_api/views.py unchanged.
"""
from quiz_api.question_types import normalise_question_type as _normalise_question_type


QUIZ_PICKER_FIELDS = {
    'id': 'id', 'title': 'title', 'programmeId': 'programme_id',
    'programme': 'programme', 'module': 'module', 'weekId': 'week_id',
    'questions': 'questions', 'status': 'status', 'assessmentType': 'assessment_type',
    'duration': 'duration', 'passingGrade': 'passing_grade',
}


def _default_question_type_from_questions(questions, fallback="single_choice"):
    first_type = next((question.get("question_type") for question in questions if question.get("question_type")), "")
    return _normalise_question_type(first_type or fallback)
