"""Every table the timestamp reading can speak for, and the record types it deliberately does not read."""

from __future__ import annotations

from dataclasses import dataclass


#: Separates the parts of a composite title or context inside one SQL value. A
#: control character no name contains, so splitting it back is exact and a
#: search typed by a person can never match across two parts.
UNIT = '\x1f'
CURRICULUM_SCHEMA = 'curriculum'


@dataclass(frozen=True)
class DerivedSource:
    """One table the timestamp reading can speak for.

    ``entity`` is the same record type the revision log records, so the two
    readings share their labels, their links, their Record type filter and their
    workspace. Naming (``title`` / ``title_fallback`` / ``context``) defaults to
    what that registration declares; it is spelled out here only where the
    physical column names differ from it.

    Every column name is resolved case-insensitively against the real table, so
    ``username`` finds ``"Username"`` on the enrolment schema. A naming column
    the table lacks is simply blank; a key or timestamp column it lacks takes
    the whole source out of the reading.
    """

    entity: str
    table: str
    schema: str = CURRICULUM_SCHEMA
    #: Column, or columns joined with ``:``. Defaults to the registered key.
    key: tuple = ()
    #: Stamped once, on insert. The only column that can prove a creation.
    created: str = ''
    #: ``created`` when the column really is insert-only; ``recorded`` when a
    #: later save may rewrite it (a resubmission, an upsert).
    created_action: str = 'created'
    #: The last write.
    updated: str = ''
    #: The archive / soft-delete stamp.
    deleted: str = ''
    reason: str = ''
    via_parent: str = ''
    #: Who created the row, as the row records it.
    creator: str = ''
    #: Who wrote the row last, as the row records it.
    last_writer: str = ''
    archiver: str = ''
    #: Further events the row stamps: ``(column, action, actor_column)``.
    extra: tuple = ()
    title: tuple | None = None
    title_join: str | None = None
    title_fallback: tuple | None = None
    context: tuple | None = None
    #: Where this record type lives, when the registration does not say.
    href: str = ''
    #: Which connection alias the application writes this table through.
    using: str = 'default'


def _source(entity, table, **options):
    return DerivedSource(entity=entity, table=table, **options)


# The curriculum's six, exactly as the trail has always read them: the same
# tables, keys, names and links. The rest of the curriculum's audited tables
# are small enough to add; quiz questions (~88k) and answers (~355k) are not --
# they are written in bulk with their quiz, every import would put thousands of
# rows in the feed, and the quiz's own row already says when it moved.
_CURRICULUM_ARCHIVE = {'deleted': 'deleted_at', 'reason': 'deleted_by', 'via_parent': 'deleted_via_parent'}
_STAMPED = {'created': 'created_at', 'updated': 'updated_at'}
CURRICULUM_SOURCES = (
    _source('module', 'modules', key=('module_catalogue_id',), title=('title',), context=('programme_name',),
            href='/curriculum/module-builder', **_STAMPED, **_CURRICULUM_ARCHIVE),
    _source('week', 'weeks', key=('id',), title=('title',), context=('module_catalogue_id',),
            href='/curriculum/week-builder', **_STAMPED, **_CURRICULUM_ARCHIVE),
    _source('component', 'components', key=('id',), title=('title',), context=('module_catalogue_id',),
            href='/curriculum/module-builder', **_STAMPED, **_CURRICULUM_ARCHIVE),
    _source('cohort', 'cohorts', key=('cohort_id',), title=('cohort_name',), context=('programme_name',),
            href='/curriculum/cohorts', **_STAMPED, **_CURRICULUM_ARCHIVE),
    _source('group', 'groups', key=('group_id',), title=('group_name',), context=('programme_name',),
            href='/curriculum/groups', **_STAMPED, **_CURRICULUM_ARCHIVE),
    # The key column differs by deployment; ``programme_key`` resolves it.
    _source('programme', 'programmes', key=(), title=('name',), context=('standard',),
            href='/curriculum/programmes', creator='created_by', **_STAMPED, **_CURRICULUM_ARCHIVE),
    # The rest name themselves the way the revision log names them, and link
    # where `quality.ENTITY_LABELS` says their records live.
    _source('module_details', 'module_details', key=('module_catalogue_id',), title=('module_catalogue_id',),
            **_STAMPED, **_CURRICULUM_ARCHIVE),
    _source('module_completion', 'module_completion_criteria', key=('module_catalogue_id',),
            title=('module_catalogue_id',), **_STAMPED, **_CURRICULUM_ARCHIVE),
    _source('ksb_mapping', 'ksb_mappings', key=('id',), title=('ksb_code',), context=('module_catalogue_id',),
            **_STAMPED, **_CURRICULUM_ARCHIVE),
    _source('week_template', 'week_templates', key=('id',), title=('title',), **_STAMPED, **_CURRICULUM_ARCHIVE),
    _source('week_template_component', 'week_template_components', key=('id',), title=('title',), **_STAMPED),
    _source('holiday', 'holidays', key=('id',), title=('name',), **_STAMPED),
    _source('quiz', 'quizzes', key=('id',), title=('title',), **_STAMPED),
)
# Everything else. Each line was checked against the live catalogue: the stamp
# columns exist, are set by a default or by the write path, and -- for the ones
# called ``created`` -- are not rewritten by any later save in the code.
_ENROLMENT_STAMPED = {'created': 'Created_at', 'updated': 'Updated_at', 'using': 'enrolment'}
LMS_SOURCES = (
    # Administration -- the staff directory.
    _source('staff_record', 'Staff_users', schema='enrolment', **_ENROLMENT_STAMPED),

    # Employers.
    _source('organisation', 'Organisations', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('employer_contact', 'Employers', schema='enrolment', **_ENROLMENT_STAMPED),

    # Enrolment. ``Created_users`` (the learner record) is absent on purpose:
    # it has no creation or update stamp at all, only a signature time.
    _source('learner_profile', 'learners', schema='Learner', using='enrolment', **_STAMPED),
    _source('apprenticeship_agreement', 'Apprenticeship_Agreements', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('eligibility_review', 'Review_Eligibility', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('enrolment_review', 'Enrolment_Reviews', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('extended_ilr', 'Extended_ILR', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('health_safety_review', 'Review_Health_Safety', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('ilr_document', 'ILR_Documents', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('rpl_review', 'Review_RPL', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('training_plan_document', 'Training_Plan_Documents', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('written_agreement', 'Written_Agreements', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('wizard_cv_job', 'Wizard_Cv_Job', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('wizard_ksb_assessment', 'Wizard_Ksb_Assessments', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('wizard_personal_details', 'Wizard_Personal_Details', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('wizard_plr', 'Wizard_Plr', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('wizard_plr_record', 'Wizard_Plr_Records', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('wizard_policy_ack', 'Wizard_Policy_Acks', schema='enrolment', **_ENROLMENT_STAMPED),
    _source('wizard_skills_radar', 'Wizard_Skills_Radar', schema='enrolment', **_ENROLMENT_STAMPED),
    # Only a last-write stamp: a regenerated document moves it, so it can say
    # when the document was last there and nothing about when it began.
    _source('enrolment_document', 'Enrolment_Documents', schema='enrolment', updated='Updated_at', using='enrolment'),

    # Coach. The review tables sit in the curriculum schema but belong to the
    # coach's workspace, which is where the revision log files them too.
    _source('coach_meeting', 'coach_calendar_event', schema='Coach', **_STAMPED),
    _source('absence_report', 'coach_absence_report', schema='Coach', **_STAMPED),
    _source('review_instance', 'review_instances', creator='created_by', last_writer='updated_by', **_STAMPED),
    _source('review_answer', 'review_instance_answers', last_writer='answered_by', **_STAMPED),
    _source('review_signature', 'review_instance_signatures', last_writer='signed_by', **_STAMPED),
    _source('learner_review_addition', 'learner_review_additions', creator='created_by', last_writer='updated_by',
            deleted='deleted_at', archiver='deleted_by', **_STAMPED),
    # One row per reopen / override, inserted at the moment it happened.
    _source('review_reopen', 'review_instance_reopens', created='changed_at', creator='changed_by'),
    _source('review_manual_override', 'review_instance_manual_overrides', created='changed_at', creator='changed_by'),
    _source('progress_review_run', 'progress_review_runs', schema='Learner', last_writer='generated_by',
            using='enrolment', **_STAMPED),
    # A resubmission can move ``submitted_at``, so it cannot prove a creation.
    # Marking is its own event, by whoever the row says marked it.
    _source('assignment_submission', 'learning_reflection_submissions', schema='Learner', created='submitted_at',
            created_action='recorded', extra=(('reviewed_at', 'updated', 'reviewed_by'),), using='enrolment'),

    # Learner.
    _source('evidence_file', 'evidence_files', schema='Learner', created='uploaded_at', creator='uploaded_by',
            using='enrolment'),
    # Engagement.
    _source('engagement_event', 'events', schema='Engagement', **_STAMPED),
    _source('flash_card_deck', 'flash_card_decks', schema='Engagement', **_STAMPED),
    _source('flash_card', 'flash_cards', schema='Engagement', **_STAMPED),
    _source('points_rule', 'points_rules', schema='Engagement', **_STAMPED),
    _source('reward', 'rewards', schema='Engagement', **_STAMPED),
    _source('points_grant', 'points_grants', schema='Engagement', created='awarded_at', creator='awarded_by'),
    _source('recognition', 'recognitions', schema='Engagement', created='awarded_at', creator='awarded_by'),
    _source('club_membership', 'club_memberships', schema='Engagement', created='assigned_at', creator='assigned_by'),
    _source('event_booking', 'event_bookings', schema='Engagement', created='booked_at',
            extra=(('cancelled_at', 'updated', ''),)),
    _source('voucher_claim', 'voucher_claims', schema='Engagement', created='requested_at',
            extra=(('reviewed_at', 'updated', 'reviewed_by'),)),
    _source('attendance_intervention', 'attendance_interventions', schema='Engagement', created='created_at',
            creator='created_by', extra=(('resolved_at', 'updated', ''),)),
    # Re-marking moves ``marked_at``: the last marking, not the first.
    _source('event_attendance', 'event_attendance', schema='Engagement', updated='marked_at',
            last_writer='marked_by'),
    _source('club_meeting_attendance', 'club_meeting_attendance', schema='Engagement', updated='marked_at',
            last_writer='marked_by'),

    # Audit. Two families write here -- Learner Log Pro's "Audit" schema and the
    # manual audit's "Manual_audit" -- and both are read, because both are
    # where an auditor's corrections land.
    _source('manual_signoff', 'monthly_audit_signoffs', schema='Audit', title=('signer_role', 'signer_name'),
            last_writer='signer_name', using='audit', **_STAMPED),
    _source('evidence_override', 'learner_evidence_overrides', schema='Audit', creator='uploaded_by',
            deleted='archived_at', archiver='archived_by', extra=(('deleted_at', 'deleted', ''),), using='audit',
            **_STAMPED),
    _source('evidence_override', 'learner_evidence_overrides', schema='Manual_audit', creator='uploaded_by',
            deleted='archived_at', archiver='archived_by', extra=(('deleted_at', 'deleted', ''),), using='audit',
            **_STAMPED),
    _source('activity_override', 'activity_overrides', schema='Audit', key=('aptem_id', 'activity_id'),
            last_writer='updated_by', using='audit', **_STAMPED),
    _source('activity_override', 'activity_overrides', schema='Manual_audit', key=('aptem_id', 'activity_id'),
            last_writer='updated_by', using='audit', **_STAMPED),
    # Upserts with only a last-write stamp.
    _source('profile_override', 'learner_profile_overrides', schema='Audit', key=('learner_id',), title=('learner_id',),
            updated='updated_at', last_writer='updated_by', using='audit'),
    _source('activity_annotation', 'activity_annotations', schema='Audit', key=('component_id',),
            updated='updated_at', last_writer='updated_by', using='audit'),
    _source('activity_annotation', 'activity_annotations', schema='Manual_audit', key=('component_id',),
            updated='updated_at', last_writer='updated_by', using='audit'),
    _source('manual_hours_override', 'learner_hours_overrides', schema='Manual_audit', key=('aptem_id', 'period'),
            updated='updated_at', last_writer='updated_by', using='audit'),
    _source('manual_date_override', 'learner_profile_date_overrides', schema='Manual_audit', key=('aptem_id',),
            updated='updated_at', last_writer='updated_by', using='audit'),
    # An append-only log: one row per change, stamped when it was made.
    _source('manual_plan_event', 'plan_events', schema='Manual_audit', created='at', creator='actor', using='audit'),

    # Platform -- who opened a conversation with whom. Messages are left out:
    # a row per message is a read of private correspondence, and the revision
    # log already records what an audit needs from them.
    _source('chat_conversation', 'conversations', schema='chat', title=('coach_id', 'learner_id'), title_join=' › ',
            **_STAMPED),
)
DERIVED_AUDIT_SOURCES = CURRICULUM_SOURCES + LMS_SOURCES
#: Record types the revision log knows that this reading deliberately does not
#: read, and why -- so the gap is stated rather than left for somebody to find.
NOT_DERIVABLE = {
    'learner_record': 'enrolment."Created_users" keeps no creation or update stamp.',
    'quiz_attempt': 'Not a table: an attempt is stored inside the learner\'s progress record.',
    'quiz_question': '~88k rows written in bulk with their quiz; the quiz row already dates the change.',
    'quiz_answer': '~355k rows written in bulk with their question; the quiz row already dates the change.',
    # Read-only access would be safe; it is left out so this reading never
    # depends on Teams scheduling tables. Its saves are in the revision log.
    'live_session': 'Teams-linked series; kept out of the timestamp reading by scope, not by evidence.',
    'club': 'No timestamp columns.',
    'club_meeting': 'No timestamp columns.',
    'chat_message': 'Private correspondence; recorded by the revision log only.',
    'chat_message_deletion': 'Private correspondence; recorded by the revision log only.',
}
