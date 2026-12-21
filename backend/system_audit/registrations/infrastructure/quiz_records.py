"""Register quizzes, their questions and their answers for audit.

Moved from system_audit/records.py unchanged.
"""
import logging

from system_audit.registrations.domain.record_rules import ROW_TIMESTAMPS
from system_audit.writes import attach_bulk_capture, register_model

logger = logging.getLogger('system_audit.records')


def register_quiz_records():
    """Quizzes, their questions and their answers.

    Registered under ``curriculum`` rather than a workspace of their own,
    because that is what they are: the tables live in the ``curriculum`` schema
    and a quiz is authored beside the module it belongs to. The Curriculum
    trail was already answering "who changed this component"; it can now answer
    "who changed the answer that made this question right".

    ``uploaded_file`` is not collected. It is the storage path of the imported
    package, which is a way to fetch the file rather than a fact about the quiz,
    and ``file_name`` and ``file_size`` already say which import a version came
    from.
    """
    try:
        from quiz_api.models import QuizAnswer, QuizPackage, QuizQuestion
    except Exception:
        logger.warning('Quiz records could not be registered for audit.', exc_info=True)
        return

    register_model(
        QuizPackage,
        workspace='curriculum', entity_type='quiz', label='Quiz',
        timestamps=ROW_TIMESTAMPS,
        href='/curriculum/quizzes', key='id',
        title='title',
        context=('programme', 'module', 'status'),
        parent='programme_id', status='status',
        columns=(
            'id', 'title', 'programme_id', 'programme', 'module', 'week_id', 'version',
            'questions', 'default_question_type', 'assessment_type',
            'status', 'package_type', 'file_name', 'file_size',
            'schema_valid', 'validation_message', 'mapped_components',
            'author', 'linked_courses', 'short_description', 'lesson_content',
            'duration', 'time_unit',
            # How the quiz behaves for a learner. Every one of these changes what
            # a score means, so a grade dispute is answered by what they said at
            # the time rather than by what they say now.
            'quiz_style', 'randomize_questions', 'randomize_answers',
            'show_correct_answer', 'attempt_history', 'retake_after_pass',
            'limit_attempts', 'passing_grade', 'retake_points_cut',
            'published_at',
        ),
    )

    register_model(
        QuizQuestion,
        workspace='curriculum', entity_type='quiz_question', label='Quiz question',
        timestamps=ROW_TIMESTAMPS,
        href='/curriculum/quizzes', key='id',
        title='question_text',
        context=('question_type', 'points', 'is_archived'),
        parent='quiz_id', status='question_type',
        columns=(
            'id', 'quiz_id', 'question_text', 'question_type', 'points',
            'sort_order', 'explanation', 'is_archived',
        ),
    )

    register_model(
        QuizAnswer,
        workspace='curriculum', entity_type='quiz_answer', label='Quiz answer',
        timestamps=ROW_TIMESTAMPS,
        href='/curriculum/quizzes', key='id',
        title='answer_text',
        # Whether this is the right answer is the whole point of the record, so
        # it is on the line rather than only in the diff.
        context=('is_correct', 'sort_order'),
        parent='question_id',
        columns=('id', 'question_id', 'answer_text', 'is_correct', 'sort_order'),
    )

    for model, entity in (
        (QuizPackage, 'quiz'),
        (QuizQuestion, 'quiz_question'),
        (QuizAnswer, 'quiz_answer'),
    ):
        attach_bulk_capture(model, entity)
