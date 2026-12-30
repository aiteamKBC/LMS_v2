"""Register the enrolment wizard's records for audit.

Moved from system_audit/records.py unchanged.
"""
import logging

from system_audit.registrations.domain.record_rules import ROW_TIMESTAMPS
from system_audit.writes import attach_bulk_capture, register, register_model

logger = logging.getLogger('system_audit.records')


def register_enrolment_wizard_records():
    """The enrolment wizard, step by step.

    Eight tables the learner and the enrolment officer fill in together. They
    had no audit coverage of any kind: ``enrolment_api`` never registered
    anything, so nine ``update_or_create`` calls in ``wizard_steps.py`` wrote a
    learner's personal details, self-assessment, prior learning and policy
    acknowledgements with nothing recording that they had.

    ``ExtendedIlr.wizard_draft`` is deliberately not collected. It is a resume
    snapshot holding a copy of every step below, so recording it would write a
    second revision of the same edit on every save -- the exact duplication
    ``record_rows`` exists to avoid. ``answers`` IS collected: that is the ILR
    questionnaire itself, and no per-step table holds it.
    """
    try:
        from enrolment_api.models import (
            ExtendedIlr,
            WizardCvJob,
            WizardKsbAssessment,
            WizardPersonalDetails,
            WizardPlr,
            WizardPlrRecord,
            WizardPolicyAck,
            WizardSkillsRadar,
        )
    except Exception:
        logger.warning('Enrolment wizard records could not be registered for audit.', exc_info=True)
        return

    register_model(
        ExtendedIlr,
        workspace='admin',
        entity_type='extended_ilr',
        timestamps=ROW_TIMESTAMPS,
        label='Extended ILR',
        href='/users',
        key='id',
        title='learner_name',
        title_fallback='learner_kind',
        context=('learner_kind', 'completed'),
        parent='learner_id',
        using='enrolment',
        json_columns={'answers'},
        columns=(
            'id', 'learner_kind', 'learner_id', 'learner_name',
            'answers',
            'learner_signed', 'learner_signed_date',
            'provider_signed', 'provider_signed_date',
            'completed',
        ),
    )

    register_model(
        WizardPersonalDetails,
        workspace='admin',
        entity_type='wizard_personal_details',
        timestamps=ROW_TIMESTAMPS,
        label='Enrolment: personal details',
        href='/users',
        key='id',
        title=('first_name', 'last_name'),
        title_fallback='email',
        context=('email', 'signature_date'),
        parent='learner_id',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id',
            'first_name', 'last_name', 'email', 'signature_date',
            'phone', 'address', 'date_of_birth', 'age', 'sex',
        ),
        # The same set `learner_record` redacts, for the same reason: this table
        # is where a learner types them in the first place, so recording the
        # values here would defeat redacting them there.
        redact=('phone', 'address', 'date_of_birth', 'age', 'sex'),
    )

    register_model(
        WizardSkillsRadar,
        workspace='admin',
        entity_type='wizard_skills_radar',
        timestamps=ROW_TIMESTAMPS,
        label='Enrolment: skills radar',
        href='/users',
        key='id',
        title='standard_id',
        parent='learner_id',
        using='enrolment',
        columns=('id', 'learner_kind', 'learner_id', 'standard_id'),
    )

    register_model(
        WizardKsbAssessment,
        workspace='admin',
        entity_type='wizard_ksb_assessment',
        timestamps=ROW_TIMESTAMPS,
        label='Enrolment: KSB self-assessment',
        href='/users',
        key='id',
        title='ksb_id',
        context=('level', 'due_date'),
        parent='learner_id',
        status='level',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id', 'ksb_id',
            # The rating and the plan agreed off it. Recorded in full: this is
            # the learner's starting point, and a later dispute about how far
            # they have come is answered by what it said at the start.
            'level', 'score', 'note', 'action_text', 'action', 'goal', 'due_date',
        ),
        # `evidence_files` is left out on the module rule for evidence links: a
        # digest of a file URL is useless and the URL itself is a way in.
    )

    register_model(
        WizardPlr,
        workspace='admin',
        entity_type='wizard_plr',
        timestamps=ROW_TIMESTAMPS,
        label='Enrolment: personal learning record',
        href='/users',
        key='id',
        parent='learner_id',
        using='enrolment',
        columns=('id', 'learner_kind', 'learner_id', 'uln'),
        # As on the RPL sheet: the ULN identifies a person nationally.
        redact=('uln',),
    )

    register_model(
        WizardPlrRecord,
        workspace='admin',
        entity_type='wizard_plr_record',
        timestamps=ROW_TIMESTAMPS,
        label='Enrolment: prior qualification',
        href='/users',
        key='id',
        title=('qualification_type', 'subject'),
        title_join=' — ',
        title_fallback='record_ref',
        context=('place_of_study', 'award_date', 'grade'),
        parent='learner_id',
        using='enrolment',
        # Prior attainment in full. It is the evidence an RPL reduction rests
        # on, so a change to it is a change to how much programme a learner is
        # funded for.
        columns=(
            'id', 'learner_kind', 'learner_id', 'record_ref',
            'place_of_study', 'qualification_type', 'subject', 'level',
            'award_date', 'credits', 'grade', 'record_type',
            # Not `evidence`: its blob paths locate files rather than describe them.
            'start_date', 'end_date',
        ),
    )

    register_model(
        WizardCvJob,
        workspace='admin',
        entity_type='wizard_cv_job',
        timestamps=ROW_TIMESTAMPS,
        label='Enrolment: CV and job role',
        href='/users',
        key='id',
        context=('functional_skills_enrol',),
        parent='learner_id',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id',
            'pm_qualifications', 'functional_skills_enrol',
            'cv_file', 'experience_text',
            # Not `documents`: its blob paths locate files rather than describe them.
            'highest_qualification', 'highest_qualification_field',
            'has_field_qualification', 'highest_field_qualification',
            'gcse_english', 'gcse_maths',
        ),
        # A CV and a free-text work history are a person's own account of
        # themselves, held here only to be read during enrolment. That they were
        # changed is auditable; their contents are not.
        redact=('cv_file', 'experience_text'),
    )

    register_model(
        WizardPolicyAck,
        workspace='admin',
        entity_type='wizard_policy_ack',
        timestamps=ROW_TIMESTAMPS,
        label='Enrolment: policy acknowledgement',
        href='/users',
        key='id',
        title='policy_id',
        context=('acknowledged', 'acknowledged_at'),
        parent='learner_id',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id',
            'policy_id', 'acknowledged', 'acknowledged_at',
        ),
    )

    # Uploaded and signed enrolment documents. A raw table rather than a model:
    # `enrolment_api.documents` writes it with four raw statements and records
    # each one itself through `record_table_rows`, so there is no signal to
    # connect and nothing here but the declaration of what may be kept.
    register(
        'Enrolment_Documents',
        workspace='admin',
        entity_type='enrolment_document',
        label='Enrolment document',
        href='/users',
        key='id',
        title=('learner_name', 'doc_name'),
        title_join=' — ',
        title_fallback='doc_type',
        context=('doc_type', 'generated_at', 'signed'),
        parent='learner_id',
        status='signed',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id', 'learner_name',
            'doc_type', 'doc_name', 'size_bytes', 'signed', 'generated_at',
            # Whether each party has signed, never the drawing itself. The
            # write path reduces the signature to this boolean before it ever
            # reaches here, so the image cannot arrive even by accident.
            'learner_signed_name', 'learner_signed_at', 'learner_has_signature',
            'employer_signed_name', 'employer_signed_at', 'employer_has_signature',
        ),
    )

    for model, entity in (
        (ExtendedIlr, 'extended_ilr'),
        (WizardPersonalDetails, 'wizard_personal_details'),
        (WizardSkillsRadar, 'wizard_skills_radar'),
        (WizardKsbAssessment, 'wizard_ksb_assessment'),
        (WizardPlr, 'wizard_plr'),
        (WizardPlrRecord, 'wizard_plr_record'),
        (WizardCvJob, 'wizard_cv_job'),
        (WizardPolicyAck, 'wizard_policy_ack'),
    ):
        attach_bulk_capture(model, entity)
