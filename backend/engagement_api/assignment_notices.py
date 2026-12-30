"""Write notification intents in the same transaction as new assignments."""
from datetime import datetime
import os

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from learner_api.models import EnrolmentUser

from .models import FeedbackAssignment, FeedbackAssignmentNotice, FeedbackEventCampaign


def activation_time():
    """Dispatch is opt-in, with an explicit timezone-aware cutover."""
    if os.environ.get('FEEDBACK_ASSIGNMENT_EMAILS_ENABLED', '').lower() != 'true':
        return None
    try:
        start = parse_datetime(os.environ.get('FEEDBACK_ASSIGNMENT_EMAILS_START_AT', ''))
    except ValueError:
        return None
    return start if start is not None and timezone.is_aware(start) else None


def is_new(*dates: datetime | None):
    start = activation_time()
    return start is not None and all(date is not None and date >= start for date in dates)


def queue_notice(kind, source_id, form_id, subject_id):
    FeedbackAssignmentNotice.objects.get_or_create(
        kind=kind, source_id=source_id, form_id=form_id, subject_id=subject_id,
    )


def _general_recipients(assignment, already_assigned):
    if assignment.target_type == 'learner':
        if assignment.target_id not in already_assigned:
            yield int(assignment.target_id)
        return
    learner_ids = EnrolmentUser.all_learners.order_by('pk').values_list('pk', flat=True)
    yield from (identifier for identifier in learner_ids.iterator(chunk_size=1000)
                if str(identifier) not in already_assigned)


def queue_general_assignment(assignment):
    if not is_new(assignment.assigned_at):
        return
    prior = FeedbackAssignment.objects.filter(form_id=assignment.form_id).exclude(pk=assignment.pk)
    if prior.filter(target_type='all_learners').exists():
        return
    # A specific assignment already grants access, even if its notice was
    # never enabled. A later All Learners assignment only adds new people.
    already_assigned = {identifier for identifier in prior.filter(target_type='learner').values_list(
        'target_id', flat=True,
    ) if identifier and identifier.isdecimal()}
    batch = []
    for recipient in _general_recipients(assignment, already_assigned):
        batch.append(FeedbackAssignmentNotice(kind='general', source_id=assignment.form_id,
                                              form_id=assignment.form_id, subject_id=recipient))
        if len(batch) == 1000:
            FeedbackAssignmentNotice.objects.bulk_create(batch, ignore_conflicts=True)
            batch.clear()
    if batch:
        FeedbackAssignmentNotice.objects.bulk_create(batch, ignore_conflicts=True)


def queue_delivery_recipient(recipient, delivery, source_date):
    if is_new(recipient.assigned_at, source_date):
        queue_notice('delivery', recipient.pk, delivery.form_id, recipient.learner_id)


def review_completed_since_publication(completed_at: datetime, published_at: datetime | None) -> bool:
    return published_at is not None and completed_at >= published_at


def queue_review_delivery(delivery):
    if (is_new(delivery.assigned_at, delivery.completed_at)
            and review_completed_since_publication(delivery.completed_at, delivery.form.published_at)):
        queue_notice('review', delivery.pk, delivery.form_id, delivery.learner_id)


def queue_employer_delivery(delivery):
    if (is_new(delivery.assigned_at, delivery.completed_at)
            and review_completed_since_publication(delivery.completed_at, delivery.form.published_at)):
        queue_notice('employer', delivery.pk, delivery.form_id, delivery.employer_id)


def queue_attendee_recipient(recipient):
    if recipient.learner_id and is_new(recipient.created_at):
        queue_notice('attendee', recipient.pk, recipient.form_id, recipient.learner_id)


def queue_confirmed_event_recipient(recipient):
    start = activation_time()
    if start is None or not recipient.learner_id:
        return
    # The assignment is the campaign/recipient pair. Either can be new when
    # staff add a form to a roster or add a person to an existing campaign.
    campaigns = FeedbackEventCampaign.objects.filter(event_id=recipient.event_id, status='open',
                                                      form__status='published', form__form_type='post_event')
    if recipient.created_at < start:
        campaigns = campaigns.filter(created_at__gte=start)
    for form_id in campaigns.values_list('form_id', flat=True):
        queue_notice('event', recipient.pk, form_id, recipient.learner_id)
