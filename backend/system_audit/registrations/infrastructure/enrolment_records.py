"""Register the enrolment DB's learner, staff, employer and organisation records, and the enrolment journey, for audit.

Moved from system_audit/records.py unchanged.
"""
import logging

from system_audit.registrations.domain.record_rules import ROW_TIMESTAMPS
from system_audit.writes import attach_bulk_capture, register_model

logger = logging.getLogger('system_audit.records')


def register_enrolment_records():
    """Learner, staff, employer and organisation records on the enrolment DB."""
    try:
        from learner_api.models import Employer, EnrolmentUser, Organisation, StaffUser
    except Exception:
        logger.warning('Enrolment records could not be registered for audit.', exc_info=True)
        return

    register_model(
        EnrolmentUser,
        workspace='admin',
        entity_type='learner_record',
        label='Learner record',
        href='/users',
        # The learner's own page, which is what an auditor reading "who changed
        # their end date" is actually after.
        record_href='/users/{id}',
        key='id',
        title='username',
        # A record imported before anyone set a username still has to be
        # findable by the person it is about.
        title_fallback='email',
        # Where they sit in delivery, which is the line the trail reads under
        # the name -- and a save that touches only these is a move, not an edit.
        context=('programme', 'cohort', 'group'),
        parents=('programme', 'cohort', 'group'),
        parent='programme',
        status='status',
        using='enrolment',
        columns=(
            # identity
            'id', 'uuid', 'aptem_id', 'username', 'email', 'title', 'preferred_name',
            # where they sit in delivery
            'learner_type', 'status', 'type', 'programme_status',
            'programme', 'cohort', 'group', 'target_programme', 'sub_programme',
            # who looks after them
            'coach_name', 'coach_email', 'mentor', 'case_owner', 'learning_provider',
            # who they work for
            'employer', 'employer_id', 'organization', 'line_manager',
            # the dates and hours the funding rests on
            'start_date', 'end_date', 'learner_start_date', 'learner_end_date',
            'practical_period_end_date', 'apprenticeship_end_date',
            'minimum_required_hours', 'planned_hours', 'rpl_hours',
            'extended_break', 'reference_number',
            # onboarding and access
            'onboarding_status', 'onboarding_completed', 'invite_to_platform',
            'allow_access_to_checkpoint', 'allow_access_to_console', 'allow_access_to_classic',
            # personal detail -- collected so a change to it is visible, redacted
            # below so the value is not
            'date_of_birth', 'phone_number', 'address', 'current_postcode',
            'national_insurance_number', 'legal_sex', 'gender', 'age',
            'referrer', 'referrer_address', 'referrer_contact',
            'employer_address', 'contacts',
        ),
        redact=(
            'date_of_birth', 'phone_number', 'address', 'current_postcode',
            'national_insurance_number', 'legal_sex', 'gender', 'age',
            'referrer', 'referrer_address', 'referrer_contact',
            'employer_address', 'contacts',
        ),
    )

    register_model(
        StaffUser,
        workspace='admin',
        entity_type='staff_record',
        label='Staff record',
        # No `record_href`: a staff account has no page of its own -- it is
        # edited in a dialog on the directory -- so the directory is the honest
        # destination rather than a /users/<id> that would read a learner with a
        # colliding id.
        href='/users',
        key='id',
        title='username',
        title_fallback='email',
        # Their role and their access level: the two facts that make a staff
        # change worth reading at all.
        context=('position', 'access', 'organization'),
        parent='organization',
        status='status',
        json_columns=('access_extra',),
        using='enrolment',
        columns=(
            'id', 'uuid', 'username', 'email', 'title', 'preferred_name',
            'type', 'status', 'position',
            # The permission level. The single most audit-worthy field in the
            # LMS: it is the answer to "who gave them that access, and when?".
            'access', 'access_extra',
            'organization', 'case_owner', 'learning_provider', 'reference_number',
            'invite_to_platform', 'allow_access_to_checkpoint',
            'allow_access_to_console', 'allow_access_to_classic',
            'created_at', 'updated_at',
            'phone_number', 'date_of_birth', 'gender',
        ),
        redact=('phone_number', 'date_of_birth', 'gender'),
    )

    register_model(
        Employer,
        workspace='employer',
        entity_type='employer_contact',
        label='Employer contact',
        # `/employers` alone is not a route -- the employer directory is the
        # Users list, and an employer's own side page is `/employers/<id>`.
        href='/users',
        record_href='/employers/{id}',
        key='id',
        # Both halves of the name: neither identifies a contact on its own.
        title=('first_name', 'surname'),
        title_fallback='email',
        context=('email', 'town_city', 'country'),
        using='enrolment',
        columns=(
            'id', 'uuid', 'first_name', 'surname', 'email',
            'town_city', 'county', 'country',
            'signature_name', 'signature_date',
            'created_at', 'updated_at',
            'mobile', 'post_code', 'gender', 'signature',
        ),
        redact=('mobile', 'post_code', 'gender', 'signature'),
    )

    register_model(
        Organisation,
        workspace='employer',
        entity_type='organisation',
        label='Organisation',
        href='/users',
        key='id',
        title='name',
        context=('parent_name', 'city_town', 'country'),
        parent='parent_name',
        status='status',
        using='enrolment',
        columns=(
            'id', 'status', 'name', 'owner', 'category', 'group_type', 'parent_name',
            'edrs_ern_number', 'apprenticeship_agreement_id',
            'city_town', 'county', 'country', 'website', 'reference_number',
            'levy_payer', 'approx_no_of_employees', 'health_and_safety',
            'send_hours_verification_emails', 'logo_url',
            'contact_name', 'contact_role',
            'created_at', 'updated_at',
            'post_code', 'contact_email', 'contact_telephone',
        ),
        redact=('post_code', 'contact_email', 'contact_telephone'),
    )

    # Bulk writes, which no signal sees. `EnrolmentUser.all_learners` is the
    # manager every bulk site in the codebase uses -- including the programme
    # change in `learning_plan.py`, which moves a learner between programmes
    # without a single `post_save` -- and it is a plain manager, so it is
    # swapped. Its sibling `objects` is an `ApprenticeshipManager` carrying a
    # queryset class of its own; that one is reported and left alone, because
    # re-basing a hand-written queryset to win a log line would be trading a
    # working feature for the trail. See `attach_bulk_capture`.
    for model, entity in (
        (EnrolmentUser, 'learner_record'),
        (StaffUser, 'staff_record'),
        (Employer, 'employer_contact'),
        (Organisation, 'organisation'),
    ):
        attach_bulk_capture(model, entity)


def register_enrolment_journey_records():
    """The enrolment itself: reviews, their detail sheets, and the signed documents.

    ``register_enrolment_records`` above covers the *records* enrolment
    maintains -- a learner, a staff account, an employer, an organisation. This
    covers the *process*: booking an eligibility review, answering it, signing
    an apprenticeship agreement, completing a training plan. Those are the
    actions somebody asks an audit trail about after the fact -- "who decided
    this learner was eligible", "when was that agreement signed and by whom" --
    and until now none of them left a trace.

    One rule decides every allowlist here, and it is the one the module docstring
    states: the operational facts of an enrolment are recorded in full, and
    personal detail about a human being is redacted to a digest. A funding
    decision, a signature date, a programme status and a compliance answer are
    what an audit is for. A date of birth, an address and a unique learner
    number are not.

    Every ``*_signature`` column is left out of its allowlist entirely rather
    than redacted. They hold a PNG data URL drawn in the browser, so a digest of
    one says nothing a reader could use and the value itself would put a
    person's handwritten signature into a second table. Who signed, under which
    name, and at what moment are all recorded -- which is what a reader of a
    signing trail actually needs.
    """
    try:
        from learner_api.models import (
            ApprenticeshipAgreement,
            EligibilityReviewDetail,
            EnrolmentReview,
            HealthSafetyReviewDetail,
            IlrDocument,
            LearnerProfile,
            RplReviewDetail,
            TrainingPlanDocument,
            WrittenAgreement,
        )
    except Exception:
        logger.warning('Enrolment journey records could not be registered for audit.', exc_info=True)
        return

    register_model(
        EnrolmentReview,
        workspace='admin',
        entity_type='enrolment_review',
        timestamps=ROW_TIMESTAMPS,
        label='Enrolment review',
        href='/users',
        key='id',
        # Which review, for whom. The label alone repeats across every learner
        # who was booked for the same one.
        title=('learner_name', 'review_label'),
        title_join=' — ',
        title_fallback='review_type',
        context=('coach_name', 'scheduled_date', 'status'),
        parent='learner_id',
        status='status',
        using='enrolment',
        # The form and its per-section progress are parsed before diffing, so
        # answering one question reads as that question being answered rather
        # than as "the form changed".
        json_columns={'form_answers', 'section_status'},
        columns=(
            'id', 'event_key', 'review_type', 'review_label',
            'learner_kind', 'learner_id', 'learner_name', 'learner_email',
            'coach_id', 'coach_name', 'coach_email',
            'scheduled_date', 'scheduled_time', 'duration_minutes',
            'status', 'notes',
            # The meeting's identity in Graph, traceable on purpose --
            # requirement 1 of the Teams invariants. `meeting_link` is absent
            # for the same reason it is absent from `coach_meeting`: it is the
            # way into the meeting, not a fact about it.
            'meeting_provider', 'graph_event_id', 'invite_sent', 'sync_error',
            'form_answers', 'section_status', 'form_completed', 'form_completed_at',
            'reviewed_by', 'started_at',
            # The fact of each signature, never the drawing.
            'learner_signed_name', 'learner_signed_at',
            'admin_signed_name', 'admin_signed_at',
            'employer_signed_name', 'employer_signed_at', 'employer_signature_required',
            'booked_at', 'cancelled_at',
        ),
        redact=('notes', 'form_answers'),
    )

    # The three detail sheets. Each is one row per review, projected out of
    # `Form_answers` on every save, so they are registered for the same reason
    # the form itself is: the sheet is what a compliance reader opens, and a
    # diff against the sheet names the question that moved.
    review_detail_common = (
        'id', 'review_id', 'event_key', 'learner_id', 'learner_name', 'completed',
    )

    register_model(
        EligibilityReviewDetail,
        workspace='admin',
        entity_type='eligibility_review',
        timestamps=ROW_TIMESTAMPS,
        label='Eligibility review sheet',
        href='/users',
        key='id',
        title='learner_name',
        title_fallback='event_key',
        context=('programme_status', 'completed'),
        parent='learner_id',
        status='programme_status',
        using='enrolment',
        json_columns={'initial_assessments', 'diagnostic_assessments', 'fs_results'},
        columns=review_detail_common + (
            # Funding eligibility. Every one of these is a decision somebody
            # made about public money, which is the clearest case in the LMS
            # for recording a value rather than a digest of one.
            'over16', 'within_contract_time', 'paye_scheme',
            'eligible_residency', 'identity_documents_seen', 'eligibility_evidence',
            'right_to_work_england', 'fifty_percent_england', 'minimum_wage',
            # Functional skills.
            'initial_assessments', 'diagnostic_assessments',
            'exemption_english', 'exemption_maths', 'exemption_ict', 'fs_results',
            # Job role discussion.
            'holds_level2', 'level_matches_role', 'productive_purpose',
            'ksb_exposure', 'release_for_otj', 'embed_otj', 'warning_areas',
            'comments', 'programme_status',
        ),
    )

    register_model(
        RplReviewDetail,
        workspace='admin',
        entity_type='rpl_review',
        timestamps=ROW_TIMESTAMPS,
        label='RPL review sheet',
        href='/users',
        key='id',
        title='learner_name',
        title_fallback='event_key',
        context=('reported_attainment', 'completed'),
        parent='learner_id',
        using='enrolment',
        json_columns={'prior_learning_items'},
        columns=review_detail_common + (
            'prior_learning_items',
            'apprenticeship_appropriate', 'plan_aligns_standard',
            'prior_education', 'prior_work_experience', 'plan_needs_adjusting',
            'reported_attainment',
            'attainment_english', 'attainment_maths', 'attainment_ict',
            'skills_radar_notes', 'comments',
            'uln',
        ),
        # The Unique Learner Number identifies a person across every provider
        # in the country. Recorded as changed; not recorded as a value.
        redact=('uln',),
    )

    register_model(
        HealthSafetyReviewDetail,
        workspace='admin',
        entity_type='health_safety_review',
        timestamps=ROW_TIMESTAMPS,
        label='Health & safety declaration',
        href='/users',
        key='id',
        title='learner_name',
        title_fallback='event_key',
        context=('completed',),
        parent='learner_id',
        using='enrolment',
        columns=review_detail_common + (
            # Not personal health data: these are declarations about the
            # employer's workplace arrangements, and they are recorded in full
            # because the declaration is the point of the record.
            'basic_arrangements', 'day_one_induction', 'fire_safety', 'first_aid',
            'supervision', 'ppe', 'accident_recording', 'inform_changes',
            'hs_policy', 'liability_insurance',
        ),
    )

    # The signed documents. Same shape, same rule: who signed, under what name,
    # when, and what state the document reached. Never the signature image, and
    # never the storage pointer -- `container` / `blob_name` / `doc_path` locate
    # the file in Azure, which is a way to fetch it rather than a fact about it.
    register_model(
        ApprenticeshipAgreement,
        workspace='admin',
        entity_type='apprenticeship_agreement',
        timestamps=ROW_TIMESTAMPS,
        label='Apprenticeship agreement',
        href='/users',
        key='id',
        title=('apprentice_name', 'standard'),
        title_join=' — ',
        title_fallback='employer_name',
        context=('employer_name', 'start_date', 'status'),
        parent='learner_id',
        status='status',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id', 'apprentice_name',
            'employer_name', 'standard',
            'start_date', 'end_date', 'practical_start', 'practical_end',
            'duration_weeks', 'planned_otjh',
            'apprentice_signed_name', 'apprentice_signed_at',
            'employer_signed_name', 'employer_signed_at',
            'fully_signed', 'status', 'size_bytes',
            'employer_address',
        ),
        # Consistent with `learner_record` above, which redacts the same field.
        redact=('employer_address',),
    )

    register_model(
        IlrDocument,
        workspace='admin',
        entity_type='ilr_document',
        timestamps=ROW_TIMESTAMPS,
        label='ILR document',
        href='/users',
        key='id',
        title='learner_signed_name',
        title_fallback='status',
        context=('provider_signed_name', 'status'),
        parent='learner_id',
        status='status',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id',
            'learner_signed_name', 'learner_signed_at',
            'provider_signed_name', 'provider_signed_at',
            'fully_signed', 'status',
        ),
    )

    register_model(
        TrainingPlanDocument,
        workspace='admin',
        entity_type='training_plan_document',
        timestamps=ROW_TIMESTAMPS,
        label='Training plan document',
        href='/users',
        key='id',
        title='apprentice_signed_name',
        title_fallback='status',
        context=('employer_signed_name', 'provider_signed_name', 'status'),
        parent='learner_id',
        status='status',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id',
            'apprentice_signed_name', 'apprentice_position', 'apprentice_signed_at',
            'employer_signed_name', 'employer_position', 'employer_signed_at',
            'provider_signed_name', 'provider_position', 'provider_signed_at',
            'fully_signed', 'status',
        ),
    )

    register_model(
        WrittenAgreement,
        workspace='admin',
        entity_type='written_agreement',
        timestamps=ROW_TIMESTAMPS,
        label='Written agreement',
        href='/users',
        key='id',
        title='learner_signed_name',
        title_fallback='status',
        context=('employer_signed_name', 'provider_signed_name', 'status'),
        parent='learner_id',
        status='status',
        using='enrolment',
        columns=(
            'id', 'learner_kind', 'learner_id',
            'learner_signed_name', 'learner_position', 'learner_signed_at',
            'employer_signed_name', 'employer_position', 'employer_signed_at',
            'provider_signed_name', 'provider_position', 'provider_signed_at',
            'fully_signed', 'status',
        ),
    )

    register_model(
        LearnerProfile,
        workspace='admin',
        entity_type='learner_profile',
        timestamps=ROW_TIMESTAMPS,
        label='Learner delivery profile',
        href='/users',
        record_href='/users/{id}',
        key='id',
        title='full_name',
        title_fallback='email',
        context=('programme', 'cohort', 'group_name'),
        parents=('programme', 'cohort', 'group_name'),
        parent='programme_id',
        status='lifecycle_status',
        using='enrolment',
        columns=(
            'id', 'uuid', 'full_name', 'email', 'enrolment_id',
            'lifecycle_status', 'learner_type',
            'programme', 'programme_id', 'programme_status',
            'cohort', 'cohort_id', 'group_name', 'group_id',
            # The hours the funding rests on.
            'completed_hours', 'target_hours', 'minimum_hours', 'maximum_hours',
            'planned_hours', 'progress_hours', 'progress_variance', 'otjh_status',
            # Who looks after them, and the RAG rating their coach sets -- the
            # one coach action on a learner that lives on this table rather than
            # on a coach one.
            'coach_name', 'coach_email', 'coach_rag',
            'accepted_assignments', 'rejected_assignments',
            'accepted_reflections', 'rejected_reflections',
            'learner_start_date', 'learner_end_date', 'start_date', 'end_date',
            'gateway_review_date', 'alert_notify_for_epa', 'enter_epa',
            'phone_number',
        ),
        # `learning_plan` is left out rather than redacted: it is a derived copy
        # of the curriculum this learner is on, rewritten wholesale whenever the
        # programme changes, and Curriculum Studio already records the authoring
        # side of every one of those changes.
        redact=('phone_number',),
    )

    # Bulk writes, which no signal sees. All of these declare a plain manager,
    # so every one is swapped; `register_enrolment_records` above explains the
    # one case that is not.
    for model, entity in (
        (EnrolmentReview, 'enrolment_review'),
        (EligibilityReviewDetail, 'eligibility_review'),
        (RplReviewDetail, 'rpl_review'),
        (HealthSafetyReviewDetail, 'health_safety_review'),
        (ApprenticeshipAgreement, 'apprenticeship_agreement'),
        (IlrDocument, 'ilr_document'),
        (TrainingPlanDocument, 'training_plan_document'),
        (WrittenAgreement, 'written_agreement'),
        (LearnerProfile, 'learner_profile'),
    ):
        attach_bulk_capture(model, entity)
