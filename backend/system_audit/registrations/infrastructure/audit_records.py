"""Register audit and manual audit records for audit.

Moved from system_audit/records.py unchanged.
"""
from system_audit.writes import register


def register_audit_records():
    """What an auditor corrected: overrides, annotations and evidence overlays.

    Raw tables, written by ``audit_api`` and recorded at each statement through
    ``audit_api.audit_trail`` -- which also refuses to record anything written in
    the HOURS-TEST clone, so a sandbox edit can never appear in the live trail.

    Every one of these is an upsert. The row carries ``updated_by`` and
    ``updated_at``, so it says who touched it last and nothing whatever about
    what it said before; on the evidence overlay it does not even say who. These
    are the corrections that decide which activity counts and which month it
    counts in, so "what did this say before, and who changed it" is the whole
    question.

    ``actual_hours`` is deliberately absent. It already has a stronger history of
    its own -- previous and proposed values, proposer and decider each with their
    source, a source-state snapshot, a base fingerprint that makes a stale
    approval impossible, and the rule version. See ``audit_api.audit_trail``.
    """
    register(
        'activity_annotations',
        workspace='audit',
        entity_type='activity_annotation',
        label='Activity annotation',
        href='/workspace/auditor-copy',
        key='component_id',
        title='component_id',
        context=('planned_hours', 'updated_by', 'updated_at'),
        using='audit',
        json_columns={'mapped_ksbs'},
        columns=('component_id', 'planned_hours', 'mapped_ksbs', 'updated_by', 'updated_at'),
    )

    register(
        'activity_overrides',
        workspace='audit',
        entity_type='activity_override',
        label='Activity correction',
        href='/workspace/auditor-copy',
        # Synthetic, joining the table's real composite key. See
        # `audit_api.audit_trail` for why one column is not enough.
        key='override_key',
        title='activity_id',
        # What was done to the activity -- edited, deleted -- is its state.
        context=('aptem_id', 'operation', 'updated_by'),
        parent='aptem_id',
        status='operation',
        using='audit',
        # Both parsed before diffing, so a correction to one field reads as that
        # field moving. `source_payload` is what the import said and `payload` is
        # what the auditor made of it; keeping both is what lets a reader see
        # whether a correction drifted from its source.
        json_columns={'payload', 'source_payload'},
        columns=(
            'override_key', 'aptem_id', 'activity_id', 'operation', 'payload',
            'source_payload', 'updated_by', 'updated_at',
        ),
    )

    register(
        'learner_profile_overrides',
        workspace='audit',
        entity_type='profile_override',
        label='Learner profile correction',
        href='/workspace/auditor',
        key='learner_id',
        context=('updated_by', 'updated_at'),
        parent='learner_id',
        using='audit',
        # The corrections are one merged document, so it is parsed before
        # diffing: correcting an employer name should read as the employer name
        # changing, not as the whole override being replaced.
        json_columns={'values'},
        columns=('learner_id', 'values', 'updated_by', 'updated_at'),
    )

    register(
        'learner_evidence_overrides',
        workspace='audit',
        entity_type='evidence_override',
        label='Evidence correction',
        href='/workspace/auditor',
        key='evidence_id',
        title='document_name',
        title_fallback='evidence_id',
        # The date first: moving it is what moves the hours between months.
        context=('evidence_date', 'evidence_status', 'uploaded_by'),
        parent='learner_id',
        status='evidence_status',
        using='audit',
        columns=(
            'evidence_id', 'learner_id', 'is_uploaded', 'document_name', 'component_name',
            'evidence_kind', 'evidence_status', 'evidence_date',
            'source_evidence_id', 'source_activity_id', 'source_activity_month',
            'source_activity_category', 'uploaded_by', 'updated_at',
        ),
    )


def register_manual_audit_records():
    """The manual audit: its plan's own event log, and the auditor's overrides.

    Two different things, and the difference is the point.

    ``plan_events`` is registered because the plan already logs itself
    properly -- ``plan_tables.log_plan_event`` writes the entity, the action,
    the value before, the value after and the actor, from ten call sites
    covering group creation and archiving, membership, months, activities and
    exemptions. Surfacing that log is strictly better than re-deriving the same
    events from the six plan tables it describes, which would produce a second
    and vaguer account of each one.

    The overrides are registered because they log nothing. Each is an upsert
    carrying only ``updated_by`` and ``updated_at``, and between them they set a
    learner's hours, the dates that decide which month their evidence counts in,
    and whether a month is signed off at all.

    Both hours tables keep their real composite key and gain a synthetic one for
    the trail to index by; ``manual_audit_api.audit_trail`` explains why, and
    what would have gone wrong without it.
    """
    register(
        'plan_events',
        workspace='audit',
        entity_type='manual_plan_event',
        label='Audit plan change',
        href='/workspace/auditor-manual',
        key='id',
        # "group - membership", "activity - excluded": the two together are what
        # the event actually was.
        title=('entity_type', 'action'),
        title_join=' — ',
        title_fallback='action',
        context=('entity_id', 'actor', 'at'),
        parent='entity_id',
        status='action',
        using='audit',
        # Parsed before diffing, so the trail can show which field of the plan
        # moved rather than "the event has a payload".
        json_columns={'old_value', 'new_value'},
        columns=(
            'id', 'entity_type', 'entity_id', 'action',
            'old_value', 'new_value', 'actor', 'at',
        ),
    )

    register(
        'manual_learner_hours_overrides',
        workspace='audit',
        entity_type='manual_hours_override',
        label='Manual hours override',
        href='/workspace/auditor-manual',
        key='override_key',
        title='aptem_id',
        # The period first: an override belongs to one month, and which month is
        # the first thing a reader needs to place it.
        context=('period', 'updated_by', 'updated_at'),
        parent='aptem_id',
        using='audit',
        columns=(
            'override_key', 'aptem_id', 'period',
            'planned_hours', 'actual_hours', 'not_accepted_hours',
            'updated_by', 'updated_at',
        ),
    )

    register(
        'manual_learner_profile_date_overrides',
        workspace='audit',
        entity_type='manual_date_override',
        label='Manual date override',
        href='/workspace/auditor-manual',
        key='aptem_id',
        title='aptem_id',
        context=('start_date', 'planned_end_date', 'updated_by'),
        parent='aptem_id',
        using='audit',
        columns=(
            'aptem_id', 'start_date', 'first_evidence_date', 'planned_end_date',
            'updated_by', 'updated_at',
        ),
    )

    register(
        'monthly_audit_signoffs',
        workspace='audit',
        entity_type='manual_signoff',
        label='Monthly audit sign-off',
        href='/workspace/auditor-manual',
        key='signoff_key',
        # Who signed and in what capacity. The month is in the context line.
        title=('signer_role', 'signer_name'),
        title_join=' — ',
        title_fallback='signer_role',
        context=('report_month', 'signer_name', 'signed_at'),
        parent='learner_id',
        status='signer_role',
        using='audit',
        # `signature_data` is not collected: it is the drawn signature, and who
        # signed, whether they confirmed the review and when are all here
        # already. `snapshot_hash` and `audit_version` are, because they say
        # *what* was signed off -- a sign-off whose subject cannot be identified
        # is not evidence of anything.
        columns=(
            'signoff_key', 'learner_id', 'programme_key', 'report_month', 'signer_role',
            'signer_name', 'review_confirmed', 'signed_at', 'snapshot_hash',
            'audit_version', 'updated_at',
        ),
    )
