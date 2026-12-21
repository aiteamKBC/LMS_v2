"""Resolve the form, delivery and recipient a learner may answer, and whether a module recipient is still open.

Moved from engagement_api/feedback.py unchanged.
"""
from django.db.models import Q
from django.utils import timezone
from engagement_api.feedback_delivery import (
    QR_SCHEDULE_SOURCE,
    ensure_delivery_questions,
    lecture_after_form_creation,
)
from engagement_api.feedback_forms.infrastructure.form_store import _forms_queryset
from engagement_api.models import (
    FeedbackDeliveryRecipient,
    FeedbackEventCampaign,
    FeedbackEventRecipient,
    FeedbackForm,
    FeedbackReviewDelivery,
)
from engagement_api.module_feedback import (
    MODULE_FORM_TYPES,
    assigned_active_module_ids,
    module_delivery_accessible,
    sync_module_feedback,
)
from engagement_api.review_feedback import EMPLOYER_REVIEW_FORM_TYPE, sync_review_feedback


def _assignment_for(form, learner_id):
    return form.assignments.filter(
        Q(target_type='all_learners') | Q(target_type='learner', target_id=str(learner_id)),
    ).order_by('assigned_at').first()


def _sync_review_feedback_deliveries(learner_id):
    return sync_review_feedback(learner_id)


def _learner_feedback_context(
    learner_id, *, form_id=None, delivery_id=None, event_recipient_id=None,
    review_delivery_id=None, lecture_only=False,
):
    if lecture_only and (delivery_id is None or event_recipient_id is not None or review_delivery_id is not None):
        return None, None, None
    now = timezone.now()
    if review_delivery_id is not None:
        try:
            review_delivery = FeedbackReviewDelivery.objects.select_related('form').get(
                pk=review_delivery_id, enrolment_id=learner_id, form__status='published',
            )
        except FeedbackReviewDelivery.DoesNotExist:
            return None, None, None
        form = review_delivery.form
        if form.start_date and form.start_date > now:
            return None, None, None
        return form, None, review_delivery
    if event_recipient_id is not None:
        independent = FeedbackEventRecipient.objects.select_related('form').filter(
            pk=event_recipient_id, enrolment_id=learner_id, revoked_at__isnull=True,
            form_id=form_id, form__form_type='attendee_feedback', form__status='published', form__is_current=True,
        ).first()
        if independent is not None:
            if independent.form.start_date and independent.form.start_date > now:
                return None, None, None
            return independent.form, None, independent
        try:
            recipient = FeedbackEventRecipient.objects.select_related('event').get(
                pk=event_recipient_id, enrolment_id=learner_id,
                revoked_at__isnull=True, invite_status='sent',
            )
            campaign = FeedbackEventCampaign.objects.select_related('form').get(
                event=recipient.event, form_id=form_id, status='open',
                form__status='published', form__form_type='post_event',
            )
        except (FeedbackEventRecipient.DoesNotExist, FeedbackEventCampaign.DoesNotExist):
            return None, None, None
        return campaign.form, None, recipient
    if delivery_id is not None:
        try:
            recipient = FeedbackDeliveryRecipient.objects.select_related('delivery__form').get(
                delivery_id=delivery_id, enrolment_id=learner_id, revoked_at__isnull=True,
                delivery__status='open',
                delivery__form__status='published',
                **({'delivery__form__form_type': 'post_lecture'} if lecture_only else {}),
            )
        except FeedbackDeliveryRecipient.DoesNotExist:
            return None, None, None
        form, delivery = recipient.delivery.form, recipient.delivery
        if form.form_type == 'post_lecture' and getattr(delivery, 'attendance_source', '') == QR_SCHEDULE_SOURCE:
            return None, None, None
        if lecture_only and form.form_type != 'post_lecture':
            return None, None, None
        if form.form_type in MODULE_FORM_TYPES and not module_delivery_accessible(delivery, learner_id):
            return None, None, None
        if form.form_type in MODULE_FORM_TYPES:
            sync_module_feedback(learner_id)
            recipient.refresh_from_db(fields=['available_at', 'revoked_at'])
            if recipient.revoked_at is not None or recipient.available_at is None or recipient.available_at > now:
                return None, None, None
        elif delivery.available_at > now:
            return None, None, None
        if form.start_date and form.start_date > now:
            return None, None, None
        if form.form_type == 'post_lecture':
            if not lecture_after_form_creation(form, delivery.starts_at):
                return None, None, None
            if getattr(recipient, 'public_claimed_at', None) is not None and delivery.module_catalogue_id not in assigned_active_module_ids(learner_id):
                return None, None, None
            ensure_delivery_questions(delivery)
        return form, delivery, recipient
    try:
        form = _forms_queryset().get(pk=form_id, status='published')
    except FeedbackForm.DoesNotExist:
        return None, None, None
    if (form.start_date and form.start_date > now) or not _assignment_for(form, learner_id):
        return None, None, None
    if form.form_type == EMPLOYER_REVIEW_FORM_TYPE:
        return None, None, None
    return form, None, None


def _module_recipient_open_for_write(form, recipient):
    """Called inside atomic: serialize first responses with schedule updates."""
    if form.form_type not in MODULE_FORM_TYPES:
        return True
    locked = FeedbackDeliveryRecipient.objects.select_for_update().get(pk=recipient.pk)
    return locked.revoked_at is None and locked.available_at is not None and locked.available_at <= timezone.now()
