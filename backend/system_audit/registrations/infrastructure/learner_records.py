"""Register learner records for audit.

Moved from system_audit/records.py unchanged.
"""
from system_audit.writes import register


def register_learner_records():
    """What a learner submits, plus presentation metadata for retained history.

    Evidence files are written by raw SQL that records itself. Nothing is
    connected to a signal here. The monthly-report registration is retained
    only so revisions already stored in the Audit Trail keep their label,
    workspace and readable fields after the obsolete source table and writer
    are retired.

    These belong to the ``learner`` workspace rather than to ``admin``, because
    the person who performs the action is the learner. The Coach workspace
    already covers what happens to the work afterwards.

    Not registered, deliberately, and each for a stated reason:

    * ``learner_attendance_details`` -- five raw statements in
      ``teams_attendance``, every one of them either a schema backfill or a
      write of what Microsoft Graph reported. ``versioning`` states the rule
      this follows: attendance polled from Graph is machine traffic, and
      recording it would bury the edits people actually made.
    * ``"Learner".reviews`` in ``calendar`` -- a mirror kept in step with a
      booking that is already recorded on ``coach_meeting``. Recording it too
      would report one booking as two events.
    """
    register(
        # Not a table: the attempt lives inside the learner's progress, with
        # every answer they gave. The trail records the outcome of the attempt
        # and none of the answers -- see learner_api.quizzes.record_quiz_attempt.
        'learner_quiz_attempts',
        workspace='learner',
        entity_type='quiz_attempt',
        label='Quiz attempt',
        href='/learner',
        key='id',
        title=('learner_name', 'quiz_title'),
        title_join=' — ',
        title_fallback='quiz_id',
        context=('module_title', 'week_title', 'attempt', 'result'),
        parent='learner_id',
        status='result',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id', 'learner_name', 'quiz_id', 'quiz_title',
            'module_title', 'week_title', 'attempt', 'result', 'score_percent',
            'correct_answers', 'total_questions', 'time_taken', 'submitted_at',
            'created_at', 'updated_at',
        ),
    )

    register(
        None,
        workspace='learner',
        entity_type='monthly_report',
        label='Monthly report',
        href='/learner/monthly-logs',
        key='id',
        # Whose month. The label alone repeats across every learner that month.
        title=('learner_name', 'month_label'),
        title_join=' — ',
        title_fallback='month_key',
        context=('programme_name', 'month_key', 'status'),
        parent='learner_id',
        status='status',
        using='enrolment',
        history_only=True,
        json_columns={'summary_metrics', 'selected_ksbs'},
        columns=(
            'id', 'learner_kind', 'learner_id', 'learner_name', 'programme_name',
            'month_key', 'month_label', 'status',
            # Changes remain visible without copying private learner narratives.
            'learned_summary',
            'summary_metrics', 'selected_ksbs', 'submitted_at',
            'signed_name', 'signed_at',
        ),
        redact=('learned_summary',),
    )

    register(
        'evidence_files',
        workspace='learner',
        entity_type='evidence_file',
        label='Evidence file',
        href='/learner/evidence',
        key='id',
        title='original_filename',
        title_fallback='section_ref',
        context=('section_ref', 'status', 'uploaded_at'),
        parent='learner_profile_id',
        status='status',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_profile_id',
            'section_ref', 'plan_component_id', 'component_ref', 'progress_entry_id',
            'original_filename', 'content_type', 'size_bytes',
            'status', 'scan_result', 'uploaded_by', 'uploaded_at', 'reviewed_at',
        ),
    )
