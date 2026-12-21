"""Shape a form, its assigned count and its versions, reading the counts they need.

Moved from engagement_api/feedback.py unchanged.
"""
from engagement_api.feedback_forms.domain.form_rules import VERSIONED_FORM_TYPES
from engagement_api.feedback_forms.domain.record_payloads import _section_dict
from engagement_api.feedback_forms.domain.value_parsing import _iso
from engagement_api.feedback_forms.infrastructure.form_store import _form_has_history
from engagement_api.models import (
    EventRsvpRecipient,
    FeedbackAssignment,
    FeedbackDelivery,
    FeedbackDeliveryRecipient,
    FeedbackEmployerReviewDelivery,
    FeedbackEventRecipient,
    FeedbackForm,
    FeedbackResponse,
    FeedbackReviewDelivery,
)
from engagement_api.review_feedback import EMPLOYER_REVIEW_FORM_TYPE
from learner_api.models import EnrolmentUser


def _assigned_count(form):
    if form.form_type == 'attendee_feedback':
        return form.attendee_recipients.filter(revoked_at__isnull=True).count()
    if form.form_type == 'post_event':
        return FeedbackEventRecipient.objects.filter(
            event__feedback_campaigns__form=form,
            event__feedback_campaigns__status='open',
            revoked_at__isnull=True,
        ).distinct().count()
    if form.form_type == 'event_rsvp':
        return EventRsvpRecipient.objects.filter(
            campaign__form=form, campaign__status='open', revoked_at__isnull=True,
        ).count()
    family_ids = [form.id]
    if form.form_type in VERSIONED_FORM_TYPES:
        family_ids = list(FeedbackForm.objects.filter(template_key=form.template_key).values_list('id', flat=True))
    assignments = list(FeedbackAssignment.objects.filter(form_id__in=family_ids))
    manual_count = (
        EnrolmentUser.all_learners.count()
        if any(a.target_type == 'all_learners' for a in assignments)
        else len({a.target_id for a in assignments if a.target_type == 'learner'})
    )
    delivery_count = FeedbackDeliveryRecipient.objects.filter(
        delivery__form_id__in=family_ids, revoked_at__isnull=True,
    ).count()
    review_model = FeedbackEmployerReviewDelivery if form.form_type == EMPLOYER_REVIEW_FORM_TYPE else FeedbackReviewDelivery
    review_count = review_model.objects.filter(form_id__in=family_ids).count()
    return manual_count + delivery_count + review_count


def form_dict(form, *, include_structure=False, reporting=None):
    if reporting is None:
        response_query = FeedbackResponse.objects.filter(form=form)
        if form.form_type in VERSIONED_FORM_TYPES:
            response_query = FeedbackResponse.objects.filter(form__template_key=form.template_key)
        responses = list(response_query)
        reporting = {'assigned': _assigned_count(form), 'started': len(responses),
                     'completed': sum(r.status == 'completed' for r in responses),
                     'history': form.form_type in VERSIONED_FORM_TYPES and _form_has_history(form)}
    data = {
        'id': form.id, 'title': form.title, 'formType': form.form_type,
        'deliveryScope': form.delivery_scope,
        'templateKey': str(form.template_key), 'version': form.version,
        'isCurrent': form.is_current, 'previousVersionId': form.previous_version_id,
        'description': form.description,
        'instructions': form.instructions, 'status': form.status,
        'curriculumScope': {
            'programmeId': form.programme_id, 'programmeName': form.programme_name,
            'cohortId': form.cohort_id, 'cohortName': form.cohort_name,
            'groupId': form.group_id, 'groupName': form.group_name,
            'moduleCatalogueId': form.module_catalogue_id, 'moduleName': form.module_name,
        },
        'startDate': _iso(form.start_date), 'dueDate': _iso(form.due_date),
        'anonymousResponses': form.anonymous_responses,
        'allowSaveContinue': form.allow_save_continue,
        'allowEditAfterSubmission': form.allow_edit_after_submission,
        'createdBy': form.created_by, 'createdAt': _iso(form.created_at),
        'updatedAt': _iso(form.updated_at), 'publishedAt': _iso(form.published_at),
        'assignedCount': reporting['assigned'], 'responseCount': reporting['completed'],
        'startedCount': reporting['started'],
        'structureLocked': form.form_type not in VERSIONED_FORM_TYPES and bool(reporting['started']),
        'willCreateVersion': form.form_type in VERSIONED_FORM_TYPES and reporting['history'],
    }
    if include_structure:
        data['sections'] = [_section_dict(s) for s in form.sections.all()]
    return data


def _form_version_dict(form):
    """Return counts owned by this immutable version, not its template family."""
    assignments = list(FeedbackAssignment.objects.filter(form=form))
    manual_count = (
        EnrolmentUser.all_learners.count()
        if any(item.target_type == 'all_learners' for item in assignments)
        else len({item.target_id for item in assignments if item.target_type == 'learner'})
    )
    review_model = FeedbackEmployerReviewDelivery if form.form_type == EMPLOYER_REVIEW_FORM_TYPE else FeedbackReviewDelivery
    delivery_count = FeedbackDelivery.objects.filter(form=form).count() + review_model.objects.filter(form=form).count()
    assigned_count = manual_count + FeedbackDeliveryRecipient.objects.filter(
        delivery__form=form, revoked_at__isnull=True,
    ).count() + review_model.objects.filter(form=form).count()
    responses = FeedbackResponse.objects.filter(form=form)
    return {
        'id': form.id, 'title': form.title, 'version': form.version,
        'isCurrent': form.is_current, 'previousVersionId': form.previous_version_id,
        'status': form.status, 'createdAt': _iso(form.created_at),
        'updatedAt': _iso(form.updated_at), 'publishedAt': _iso(form.published_at),
        'deliveryCount': delivery_count, 'assignedCount': assigned_count,
        'startedCount': responses.count(),
        'responseCount': responses.filter(status='completed').count(),
    }
