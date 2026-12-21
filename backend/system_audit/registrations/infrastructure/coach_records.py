"""Register coaching meetings, absence reports and coach reviews for audit, with the submission audit columns.

Moved from system_audit/records.py unchanged.
"""
import logging

from system_audit.writes import attach_bulk_capture, register, register_model

logger = logging.getLogger('system_audit.records')


def register_coach_records():
    """Coaching meetings and absence reports."""
    try:
        from coach_api.models import CoachAbsenceReport, CoachCalendarEvent
    except Exception:
        logger.warning('Coach records could not be registered for audit.', exc_info=True)
        return

    register_model(
        CoachCalendarEvent,
        snapshot_manager='objects',
        snapshot_fields=('owner_coach_id', 'learner_profile_id'),
        workspace='coach',
        entity_type='coach_meeting',
        label='Coaching meeting',
        href='/coach/meetings',
        record_href='/coach/meetings/{id}',
        key='event_key',
        # Whose meeting, and which kind. "progress-review" alone names a
        # category, not the meeting somebody moved.
        title=('learner_name', 'event_type'),
        title_join=' — ',
        title_fallback='event_type',
        # Who runs it, when it is, and where it has got to.
        context=('owner_name', 'scheduled_date', 'status'),
        parent='learner_id',
        status='status',
        columns=(
            'event_key', 'owner_email', 'owner_name',
            'learner_id', 'learner_name', 'learner_email',
            'event_type', 'sequence', 'occurrence_number',
            'target_date', 'scheduled_date', 'scheduled_time', 'duration_minutes',
            'status', 'meeting_provider',
            # The meeting's identity in Graph, which is traceable on purpose.
            # `meeting_link` and `graph_web_link` are deliberately absent: those
            # are the way into the meeting, not a fact about it.
            'graph_event_id', 'graph_organizer_email',
            'review_template_id', 'review_instance_id', 'review_completed_at',
            'manager_signed_at', 'manager_signed_by',
            'sync_state', 'created_at', 'updated_at',
            'notes', 'review_responses',
        ),
        json_columns={'review_responses'},
        redact=('notes', 'review_responses'),
    )

    register_model(
        CoachAbsenceReport,
        workspace='coach',
        entity_type='absence_report',
        label='Absence report',
        # No `record_href`: a report is read in place on the list, which has no
        # per-report URL to link to.
        href='/coach/absence-reports',
        key='id',
        # Whose absence, from which session. The session title alone repeats
        # across every learner who missed it.
        title=('learner_name', 'session_title'),
        title_join=' — ',
        title_fallback='session_title',
        context=('session_date', 'reason_category', 'status'),
        parent='learner_id',
        status='status',
        columns=(
            'id', 'attendance_id', 'owner_email', 'owner_name',
            'learner_id', 'learner_name', 'learner_email',
            'session_title', 'session_date', 'session_time',
            'reason_category', 'reported_by', 'status',
            'evidence_provided', 'evidence_kind',
            'previous_absences', 'attendance_rate',
            'recovery_method', 'catchup_event_key',
            'created_at', 'updated_at',
            'reason', 'evidence_text', 'coach_note',
        ),
        redact=('reason', 'evidence_text', 'coach_note'),
    )

    # Bulk writes, which no signal sees. A coach meeting reaching
    # `awaiting-signature` is written as `filter(...).update(status=...)`, so
    # without this the status changes most worth tracing were the ones missing
    # from the trail. Switched on for these two models only -- see
    # `attach_bulk_capture`.
    attach_bulk_capture(CoachCalendarEvent, 'coach_meeting')
    attach_bulk_capture(CoachAbsenceReport, 'absence_report')


def register_coach_review_records():
    """Progress reviews and marking: the coach writing on a learner's record.

    These are raw tables rather than models, and they need no new capture
    mechanism. ``curriculum_api``'s ``insert_row`` / ``update_rows`` /
    ``delete_rows`` already hand every row they write to
    ``versioning.record_rows``, and ``review_instances.py`` writes through
    exactly those helpers -- so a review save has been reaching the recorder all
    along and being dropped, because the recorder had never been told these
    tables existed. Registering them is the whole change.

    Marking is the exception: it is one raw ``UPDATE`` on the ``enrolment``
    connection, so ``coach_api.views`` records it explicitly at the statement.

    Two columns are deliberately left out of the allowlists, on the rule
    ``versioning`` already applies to a meeting join link -- a stored blob that
    is an artefact or a capability rather than a fact, and that no reader of a
    diff can use:

    * ``review_instances.definition_snapshot`` -- the frozen question set. It is
      copied once when the instance is created and never edited, so carrying it
      would add a large blob to every revision to say nothing that changed.
    * ``review_instance_signatures.signature`` -- the drawn signature, a base64
      image. Who signed, under which role and when are all recorded; the image
      is not, and its absence is why a signature revision stays small enough to
      read.
    """
    register(
        'review_instances',
        workspace='coach',
        entity_type='review_instance',
        label='Progress review',
        href='/coach/progress-reviews',
        record_href='/coach/reviews/{id}',
        key='id',
        # A review instance carries no name of its own -- the title shown on
        # screen is read from the live template, which is not in this row. So it
        # is placed rather than named: whose it is, when it is due, and where it
        # has got to.
        context=('coach_email', 'target_date', 'status'),
        parent='learner_id',
        status='status',
        json_columns={'progress_snapshot'},
        columns=(
            'id', 'review_template_id', 'learner_id', 'learner_kind', 'programme_id',
            'occurrence_number', 'occurrence_source', 'occurrence_ref',
            'target_date', 'coach_email', 'calendar_event_id',
            'status', 'started_at', 'completed_at',
            'progress_snapshot',
            'created_by', 'updated_by',
        ),
    )

    register(
        'review_instance_answers',
        workspace='coach',
        entity_type='review_answer',
        label='Review answer',
        href='/coach/progress-reviews',
        key='id',
        # Named by the question, not by the answer. A trail that listed answers
        # by their own text would reproduce the review in the list; the answer
        # belongs in the diff, where a reader has asked to see it.
        title='field_id',
        parent='review_instance_id',
        # Parsed before diffing, so editing one value inside the blob reads as
        # that value moving rather than as "the answer changed".
        json_columns={'answer'},
        redact=('answer',),
        columns=(
            'id', 'review_instance_id', 'field_id', 'answer',
            'answered_by', 'answered_at',
        ),
    )

    register(
        'review_instance_signatures',
        workspace='coach',
        entity_type='review_signature',
        label='Review signature',
        href='/coach/progress-reviews',
        key='id',
        title=('role', 'signed_name'),
        title_join=' — ',
        title_fallback='role',
        parent='review_instance_id',
        columns=(
            'id', 'review_instance_id', 'role',
            'signed_by', 'signed_name', 'signed_at',
        ),
    )

    register(
        'review_instance_reopens',
        workspace='coach',
        entity_type='review_reopen',
        label='Review reopened',
        href='/coach/progress-reviews',
        key='id',
        # The move itself is the record's name: "completed to in-progress" is
        # what somebody is looking for when they ask why a signed review is open
        # again.
        title=('previous_status', 'new_status'),
        title_join=' → ',
        title_fallback='reason_code',
        context=('reason_code', 'changed_by', 'changed_at'),
        parent='review_instance_id',
        status='new_status',
        columns=(
            'id', 'review_instance_id', 'calendar_event_id',
            'previous_status', 'new_status', 'reason_code', 'note',
            'changed_by', 'changed_at',
        ),
        redact=('note',),
    )

    register(
        'review_instance_manual_overrides',
        workspace='coach',
        entity_type='review_manual_override',
        label='Review status override',
        href='/coach/progress-reviews',
        key='id',
        title=('previous_status', 'new_status'),
        title_join=' → ',
        title_fallback='reason_code',
        context=('reason_code', 'changed_by', 'changed_at'),
        parent='review_instance_id',
        status='new_status',
        columns=(
            'id', 'review_instance_id', 'calendar_event_id',
            'previous_status', 'new_status', 'reason_code', 'note',
            'changed_by', 'changed_at', 'manual_started_at',
        ),
        redact=('note',),
    )

    register(
        'learner_review_additions',
        workspace='coach',
        entity_type='learner_review_addition',
        label='Extra review for one learner',
        href='/coach/progress-reviews',
        key='id',
        title='reason_code',
        title_fallback='reason_code',
        context=('target_date', 'reason_code', 'created_by'),
        parent='learner_id',
        columns=(
            'id', 'review_template_id', 'programme_id', 'learner_id',
            'target_date', 'reason_code', 'reason',
            'created_by', 'updated_by', 'deleted_at', 'deleted_by',
        ),
        redact=('reason',),
    )

    # One row, two authors: the learner creates it by handing work in and the
    # coach edits it by deciding on that work. So it is `assignment_submission`
    # rather than `marking_decision` -- a creation recorded under the latter
    # name would have read "Marking decision created" the moment a learner
    # pressed submit, which is not what happened. It stays in the Coach
    # workspace because the decision is the audited action; the learner's side
    # shows as the record being created.
    #
    # The column list is not written here. `learner_api.submission_audit` owns
    # it, because all three write paths have to return the same columns for
    # their snapshots to be comparable, and one of them lives in another app.
    register(
        'learning_reflection_submissions',
        workspace='coach',
        entity_type='assignment_submission',
        label='Assignment submission',
        href='/coach/marking-queue',
        record_href='/coach/marking-queue/{id}',
        key='id',
        # Whose work, and which piece of it. The activity title repeats across
        # every learner who submitted the same assignment, so it cannot name the
        # record on its own.
        title=('learner_name', 'activity_title'),
        title_join=' — ',
        title_fallback='activity_title',
        context=('module_title', 'reviewed_by', 'status'),
        parent='learner_id',
        status='status',
        using='enrolment',
        columns=submission_audit_columns(),
        redact=('coach_feedback',),
    )


def submission_audit_columns():
    """The submissions allowlist, from the module that the write paths share.

    Falls back to the decision-side columns alone if `learner_api` cannot be
    imported: a narrower trail is survivable, a start-up that dies because the
    audit registry could not resolve an import is not.
    """
    try:
        from learner_api.submission_audit import SUBMISSION_AUDIT_COLUMNS

        return SUBMISSION_AUDIT_COLUMNS
    except Exception:
        logger.warning('Submission audit columns unavailable; recording the decision only.', exc_info=True)
        return (
            'id', 'learner_kind', 'learner_id', 'learner_name',
            'status', 'coach_feedback', 'reviewed_by', 'reviewed_at',
        )
