"""Build a form's recipient rows and their invitation email status.

Moved from engagement_api/feedback.py unchanged.
"""
import logging

from django.db import DatabaseError, transaction
from engagement_api.feedback_forms.domain.form_rules import VERSIONED_FORM_TYPES
from engagement_api.feedback_forms.domain.record_payloads import _invitation_email_status
from engagement_api.feedback_forms.domain.value_parsing import _iso
from engagement_api.models import (
    EventRsvpRecipient,
    FeedbackAssignment,
    FeedbackAssignmentNotice,
    FeedbackDeliveryRecipient,
    FeedbackEmployerReviewDelivery,
    FeedbackEventRecipient,
    FeedbackForm,
    FeedbackResponse,
    FeedbackReviewDelivery,
)
from engagement_api.module_feedback import MODULE_FORM_TYPES
from engagement_api.review_feedback import ALL_REVIEW_FORM_TYPES, EMPLOYER_REVIEW_FORM_TYPE
from learner_api.models import EnrolmentUser
from learner_api.placement_links import with_placements

logger = logging.getLogger('engagement_api.feedback')


def _form_recipient_rows(form):
    """Return staff-visible recipients with a type-neutral assignment context."""
    family_ids = [form.id]
    if form.form_type in VERSIONED_FORM_TYPES:
        family_ids = list(FeedbackForm.objects.filter(
            template_key=form.template_key,
        ).values_list('id', flat=True))

    delivery_recipients = list(FeedbackDeliveryRecipient.objects.select_related(
        'delivery__form',
    ).filter(
        delivery__form_id__in=family_ids, revoked_at__isnull=True,
    ).order_by('-assigned_at', '-id'))
    manual_assignments = list(FeedbackAssignment.objects.filter(
        form_id__in=family_ids,
    ).order_by('-assigned_at', '-id'))
    event_recipients = []
    if form.form_type == 'post_event':
        event_recipients = list(FeedbackEventRecipient.objects.select_related(
            'event',
        ).filter(
            event__feedback_campaigns__form_id__in=family_ids,
            event__feedback_campaigns__status='open',
            revoked_at__isnull=True,
        ).distinct().order_by('-invitation_sent_at', '-updated_at', '-id'))
    elif form.form_type == 'attendee_feedback':
        event_recipients = list(form.attendee_recipients.filter(revoked_at__isnull=True).order_by('-created_at', '-id'))
    rsvp_recipients = []
    if form.form_type == 'event_rsvp':
        rsvp_recipients = list(EventRsvpRecipient.objects.select_related('campaign__event').filter(
            campaign__form=form, campaign__status='open', revoked_at__isnull=True,
        ).order_by('-created_at', '-id'))
    review_deliveries = []
    if form.form_type in ALL_REVIEW_FORM_TYPES:
        review_model = FeedbackEmployerReviewDelivery if form.form_type == EMPLOYER_REVIEW_FORM_TYPE else FeedbackReviewDelivery
        review_deliveries = list(review_model.objects.select_related('form').filter(
            form_id__in=family_ids,
        ).order_by('-completed_at', '-id'))

    learner_ids = {str(item.enrolment_id) for item in delivery_recipients}
    learner_ids.update(str(item.target_id) for item in manual_assignments if item.target_id)
    learner_ids.update(str(item.enrolment_id) for item in event_recipients if item.enrolment_id)
    learner_ids.update(str(item.enrolment_id) for item in rsvp_recipients if item.enrolment_id)
    learner_ids.update(str(item.enrolment_id) for item in review_deliveries)
    all_assignment = next((item for item in manual_assignments if item.target_type == 'all_learners'), None)
    # Created_users contains many large JSON/document columns.  The recipient
    # report only needs these three scalar fields; selecting the full model for
    # a busy lecture form can exceed the database statement timeout.
    # Programme is a canonical placement property, not an enrolment column.
    learners_query = EnrolmentUser.all_learners.only('id', 'username', 'email')
    if all_assignment is None:
        learners_query = learners_query.filter(id__in=learner_ids)
    learners = {str(item.id): item for item in with_placements(learners_query)}

    responses = list(FeedbackResponse.objects.filter(form_id__in=family_ids))
    delivery_status = {
        (item.delivery_id, str(item.enrolment_id)): item.status
        for item in responses if item.delivery_id is not None
    }
    manual_status = {
        str(item.enrolment_id): item.status
        for item in responses
        if item.delivery_id is None and getattr(item, 'event_recipient_id', None) is None
        and getattr(item, 'review_delivery_id', None) is None
    }
    event_status = {
        (item.form_id, item.event_recipient_id): item.status
        for item in responses if getattr(item, 'event_recipient_id', None) is not None
    }
    review_response_field = 'employer_review_delivery_id' if form.form_type == EMPLOYER_REVIEW_FORM_TYPE else 'review_delivery_id'
    review_status = {getattr(item, review_response_field): item.status
                     for item in responses if getattr(item, review_response_field, None) is not None}
    rows = []
    for recipient in delivery_recipients:
        learner_id = str(recipient.enrolment_id)
        learner = learners.get(learner_id)
        delivery = recipient.delivery
        is_module = delivery.form.form_type in MODULE_FORM_TYPES
        rows.append({
            'key': f'delivery-{delivery.id}-{learner_id}',
            'deliveryId': delivery.id,
            'occurrenceKey': delivery.occurrence_key,
            'learnerId': learner_id,
            'learnerName': recipient.learner_name or getattr(learner, 'username', '') or getattr(learner, 'email', '') or f'Learner {learner_id}',
            'email': getattr(learner, 'email', '') or '',
            'programme': recipient.programme or getattr(learner, 'programme', '') or '',
            'source': 'module_assignment' if is_module else 'attendance',
            'sourceKey': f'module:{delivery.id}' if is_module else f'lecture:{delivery.id}',
            'sourceType': 'module' if is_module else 'lecture',
            'sourceLabel': MODULE_FORM_TYPES[delivery.form.form_type] if is_module else 'Lecture attendance',
            'sourceTitle': delivery.session_title,
            'sourceSubtitle': delivery.module_name,
            'sourceStartsAt': _iso(recipient.available_at if is_module else delivery.starts_at),
            'programmeId': delivery.programme_id,
            'programmeName': delivery.programme_name,
            'cohortId': delivery.cohort_id,
            'cohortName': delivery.cohort_name,
            'groupId': delivery.group_id,
            'groupName': delivery.group_name,
            'moduleCatalogueId': delivery.module_catalogue_id,
            'sessionTitle': delivery.session_title,
            'sessionStartsAt': _iso(recipient.available_at if is_module else delivery.starts_at),
            'moduleName': delivery.module_name,
            'assignedAt': _iso(recipient.assigned_at),
            'dueDate': None if is_module else _iso(recipient.due_date),
            'responseStatus': delivery_status.get((delivery.id, learner_id), 'not_started'),
            'formVersion': delivery.form.version,
            '_assignmentEmailKey': ('delivery', recipient.pk, delivery.form_id, learner_id),
        })

    manual_by_learner = {}
    for assignment in manual_assignments:
        if assignment.target_type == 'all_learners':
            for learner_id, learner in learners.items():
                manual_by_learner.setdefault(learner_id, (learner, assignment))
        elif assignment.target_id:
            learner_id = str(assignment.target_id)
            learner = learners.get(learner_id)
            if learner:
                manual_by_learner.setdefault(learner_id, (learner, assignment))
    for learner_id, (learner, assignment) in manual_by_learner.items():
        rows.append({
            'key': f'manual-{form.id}-{learner_id}',
            'deliveryId': None, 'occurrenceKey': '',
            'learnerId': learner_id,
            'learnerName': learner.username or learner.email or f'Learner {learner_id}',
            'email': learner.email or '',
            'programme': learner.programme or '',
            'source': 'manual',
            'sourceKey': 'manual',
            'sourceType': 'manual',
            'sourceLabel': 'Manual assignment',
            'sourceTitle': 'Manual assignment',
            'sourceSubtitle': '',
            'sourceStartsAt': None,
            'sessionTitle': '', 'sessionStartsAt': None, 'moduleName': '',
            'assignedAt': _iso(assignment.assigned_at),
            'dueDate': _iso(assignment.due_date or form.due_date),
            'responseStatus': manual_status.get(learner_id, 'not_started'),
            'formVersion': form.version,
            '_assignmentEmailKey': ('general', assignment.form_id, assignment.form_id, learner_id),
        })
    for recipient in event_recipients:
        learner_id = str(recipient.enrolment_id or '')
        learner = learners.get(learner_id)
        event = recipient.event
        row = {
            'key': f'event-{event.id}-{recipient.id}' if event else f'attendee-{recipient.id}',
            'deliveryId': None, 'occurrenceKey': '',
            'learnerId': learner_id,
            'learnerName': recipient.attendee_name,
            'email': recipient.attendee_email,
            'programme': getattr(learner, 'programme', '') or '',
            'source': 'event_attendance',
            'sourceKey': f'event:{event.id}' if event else 'attendee_import',
            'sourceType': 'event',
            'sourceLabel': 'Event attendance' if event else 'Imported attendees',
            'sourceTitle': event.title if event else form.title,
            'sourceSubtitle': event.location if event else recipient.organization,
            'sourceStartsAt': _iso(event.event_date) if event else None,
            # Legacy lecture fields remain present while callers migrate to
            # the neutral source fields above.
            'sessionTitle': event.title if event else '', 'sessionStartsAt': None, 'moduleName': '',
            'assignedAt': _iso(recipient.invitation_sent_at or recipient.updated_at),
            'dueDate': _iso(form.due_date),
            'responseStatus': event_status.get((form.id, recipient.id), 'not_started'),
            'formVersion': form.version,
            'recipientType': 'learner' if learner_id else 'guest',
        }
        if learner_id:
            # Learner rows use the LMS assignment path. On these rows the
            # legacy invitation state can mean LMS access was enabled.
            row['_assignmentEmailKey'] = ('event' if event else 'attendee', recipient.pk, form.pk, learner_id)
        else:
            row['assignmentEmail'] = _invitation_email_status(recipient)
        rows.append(row)
    rsvp_status = ({item.rsvp_recipient_id: item.status for item in responses if item.rsvp_recipient_id is not None}
                   if rsvp_recipients else {})
    for recipient in rsvp_recipients:
        event = recipient.campaign.event
        learner_id = str(recipient.learner_id or '')
        rows.append({
            'key': f'rsvp-{recipient.pk}',
            'deliveryId': None, 'occurrenceKey': '',
            'learnerId': learner_id, 'learnerName': recipient.recipient_name,
            'email': recipient.recipient_email, 'programme': getattr(learners.get(learner_id), 'programme', '') or '',
            'source': 'event_rsvp', 'sourceKey': f'event:{event.id}', 'sourceType': 'event',
            'sourceLabel': 'Event RSVP', 'sourceTitle': event.title, 'sourceSubtitle': event.location,
            'sourceStartsAt': _iso(event.event_date),
            'sessionTitle': event.title, 'sessionStartsAt': None, 'moduleName': '',
            'assignedAt': _iso(recipient.created_at), 'dueDate': _iso(form.due_date),
            'responseStatus': rsvp_status.get(recipient.pk, 'not_started'),
            'formVersion': form.version, 'recipientType': 'learner' if learner_id else 'guest',
            'assignmentEmail': _invitation_email_status(recipient),
        })
    for review_delivery in review_deliveries:
        learner_id = str(review_delivery.enrolment_id)
        learner = learners.get(learner_id)
        is_employer = form.form_type == EMPLOYER_REVIEW_FORM_TYPE
        learner_name = review_delivery.learner_name or getattr(learner, 'username', '') or f'Learner {learner_id}'
        email_subject = review_delivery.employer_id if is_employer else learner_id
        rows.append({
            'key': f'review-{review_delivery.id}',
            'deliveryId': None, 'occurrenceKey': str(review_delivery.source_review_id),
            'learnerId': learner_id,
            'learnerName': (review_delivery.employer_name or 'Employer awaiting link') if is_employer else learner_name,
            'relatedLearnerName': learner_name,
            'recipientType': 'employer' if is_employer else 'learner',
            'pendingReason': review_delivery.pending_reason if is_employer else '',
            'email': review_delivery.employer_email if is_employer else getattr(learner, 'email', '') or '',
            'programme': getattr(learner, 'programme', '') or '',
            'source': 'completed_review',
            'sourceKey': f'review:{review_delivery.source_review_id}',
            'sourceType': 'review',
            'sourceLabel': 'Completed review',
            'sourceTitle': review_delivery.review_name or review_delivery.review_type,
            'sourceSubtitle': f'{review_delivery.review_type} · {learner_name}' if is_employer else review_delivery.review_type,
            'sourceStartsAt': _iso(review_delivery.completed_at),
            'sessionTitle': review_delivery.review_name or review_delivery.review_type,
            'sessionStartsAt': _iso(review_delivery.completed_at),
            'moduleName': '', 'assignedAt': _iso(review_delivery.assigned_at),
            'dueDate': _iso(review_delivery.form.due_date),
            'responseStatus': ('pending_link' if is_employer and review_delivery.employer_id is None else review_status.get(review_delivery.id, 'not_started')),
            'formVersion': review_delivery.form.version,
            '_assignmentEmailKey': ('employer' if is_employer else 'review', review_delivery.pk,
                                    review_delivery.form_id, str(email_subject or '')),
        })
    return rows


def _add_assignment_email_status(rows):
    queued_rows = {}
    for row in rows:
        key = row.pop('_assignmentEmailKey', None)
        row.setdefault('assignmentEmail', {'status': 'not_sent', 'sentAt': None})
        if key is not None and key[3].isdecimal():
            queued_rows[key] = row
    if not queued_rows:
        return

    # Read the outbox only for the current page. The complete key includes
    # the recipient's exact learner and pinned form version, even in a report
    # that combines several versions or lectures.
    try:
        with transaction.atomic():
            notices = list(FeedbackAssignmentNotice.objects.filter(
                kind__in={key[0] for key in queued_rows}, source_id__in={key[1] for key in queued_rows},
                form_id__in={key[2] for key in queued_rows}, subject_id__in={int(key[3]) for key in queued_rows},
            ).values_list('kind', 'source_id', 'form_id', 'subject_id', 'state', 'updated_at'))
    except DatabaseError as exc:
        logger.warning('Could not read feedback assignment email statuses (%s).', type(exc).__name__)
        for row in queued_rows.values():
            row['assignmentEmail'] = {'status': 'unavailable', 'sentAt': None}
        return

    for kind, source_id, form_id, subject_id, state, updated_at in notices:
        row = queued_rows.get((kind, source_id, form_id, str(subject_id)))
        if row is not None:
            row['assignmentEmail'] = {'status': state, 'sentAt': _iso(updated_at) if state == 'sent' else None}
