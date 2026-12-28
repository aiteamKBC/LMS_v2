"""Resolve and send committed feedback notices from an explicitly started worker."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import DatabaseError, connection, transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone

from login import email_azure
from login.models import LoginAccount

from .assignment_notices import activation_time, review_completed_since_publication
from .feedback_delivery import QR_SCHEDULE_SOURCE, lecture_after_form_creation
from .models import (
    FeedbackAssignment, FeedbackAssignmentNotice, FeedbackDeliveryRecipient,
    FeedbackEmployerReviewDelivery, FeedbackEventCampaign, FeedbackEventRecipient,
    FeedbackForm, FeedbackResponse, FeedbackReviewDelivery,
)
from .module_feedback import MODULE_FORM_TYPES, module_delivery_accessible
from .response_emails import QUALITY_MAILBOX, quality_mail_config

MAX_ATTEMPTS = 6
PENDING_STATES = ('pending', 'retry')
EMPLOYER_REVIEW_TAG = 'employer_pr'


@dataclass(frozen=True)
class FeedbackTarget:
    form: FeedbackForm
    path: str
    response_scope: dict
    available_at: datetime | None = None
    due_at: datetime | None = None
    context: str = ''
    review_delivery: FeedbackReviewDelivery | FeedbackEmployerReviewDelivery | None = None


def _target(notice):
    form = FeedbackForm.objects.filter(pk=notice.form_id, status='published').first()
    if form is None:
        return None
    learner = str(notice.subject_id)
    scope = {'enrolment_id': learner}
    if notice.kind == 'general' and form.form_type == 'general' and notice.source_id == form.pk:
        assignment = FeedbackAssignment.objects.filter(form=form).filter(
            Q(target_type='all_learners') | Q(target_type='learner', target_id=learner),
        ).order_by('assigned_at').first()
        if assignment:
            scope.update(delivery__isnull=True, event_recipient__isnull=True, rsvp_recipient__isnull=True,
                         review_delivery__isnull=True, employer_review_delivery__isnull=True)
            return FeedbackTarget(form, f'/learner/feedback/{form.pk}', scope,
                                  form.start_date, assignment.due_date or form.due_date)
    if notice.kind == 'delivery':
        recipient = FeedbackDeliveryRecipient.objects.select_related('delivery').filter(
            pk=notice.source_id, enrolment_id=learner, revoked_at__isnull=True,
            delivery__form=form, delivery__status='open',
        ).first()
        if recipient:
            delivery = recipient.delivery
            if form.form_type in MODULE_FORM_TYPES:
                if not module_delivery_accessible(delivery, learner) or recipient.available_at is None:
                    return None
                opens = recipient.available_at
            elif (form.form_type == 'post_lecture' and delivery.attendance_source != QR_SCHEDULE_SOURCE
                  and lecture_after_form_creation(form, delivery.starts_at)):
                opens = max(delivery.available_at, delivery.ends_at or delivery.available_at)
            else:
                return None
            scope['delivery_id'] = delivery.pk
            return FeedbackTarget(form, f'/learner/feedback/delivery/{delivery.pk}', scope,
                                  max(opens, form.start_date or opens), recipient.due_date or form.due_date,
                                  delivery.session_title or delivery.module_name)
    if notice.kind == 'review':
        delivery = FeedbackReviewDelivery.objects.filter(pk=notice.source_id, enrolment_id=learner, form=form).first()
        if delivery and review_completed_since_publication(delivery.completed_at, form.published_at):
            scope['review_delivery_id'] = delivery.pk
            return FeedbackTarget(form, f'/learner/feedback/review/{delivery.pk}', scope,
                                  form.start_date, form.due_date, delivery.review_name, review_delivery=delivery)
    if notice.kind == 'employer':
        delivery = FeedbackEmployerReviewDelivery.objects.filter(
            pk=notice.source_id, employer_id=notice.subject_id, form=form, pending_reason='',
        ).first()
        if delivery and review_completed_since_publication(delivery.completed_at, form.published_at):
            return FeedbackTarget(form, f'/employers/{delivery.employer_id}/feedback/{delivery.pk}',
                                  {'employer_review_delivery_id': delivery.pk},
                                  form.start_date, form.due_date, delivery.review_name, review_delivery=delivery)
    if notice.kind in {'attendee', 'event'}:
        recipients = FeedbackEventRecipient.objects.select_related('event').filter(
            pk=notice.source_id, enrolment_id=learner, revoked_at__isnull=True,
        )
        if notice.kind == 'attendee' and form.form_type == 'attendee_feedback' and form.is_current:
            recipient = recipients.filter(form=form).first()
        elif notice.kind == 'event' and form.form_type == 'post_event':
            recipient = recipients.filter(event__feedback_campaigns__form=form,
                                          event__feedback_campaigns__status='open').first()
        else:
            return None
        if recipient:
            scope['event_recipient_id'] = recipient.pk
            opens = form.start_date
            if notice.kind == 'event' and recipient.invite_status != 'sent':
                # A new preparation may temporarily put a previously
                # confirmed assignment back in the staff confirmation step.
                later = timezone.now() + timedelta(minutes=15)
                opens = max(opens or later, later)
            return FeedbackTarget(form, f'/learner/feedback/{form.pk}?eventRecipientId={recipient.pk}', scope,
                                  opens, form.due_date, recipient.event.title if recipient.event else '')
    return None


def _message(notice, account, target, base):
    name = account.display_name or 'there'
    title = target.form.title
    link = f'{base}{target.path}'
    subject_title = (target.context or title) if target.form.form_type == 'post_lecture' else title
    subject = 'Feedback requested — ' + ' '.join(subject_title.splitlines())
    message = 'Please share your feedback.'
    if target.context:
        message = f'Please share your feedback on {target.context}.'
    if notice.kind == 'event':
        from .event_emails import event_logo_attachment, render_email
        recipient = FeedbackEventRecipient.objects.select_related('event').get(pk=notice.source_id)
        subject, text, html = render_email(recipient.event, name, link, 'post_event', notice=f'Feedback form: {title}')
        return subject, text, html, [event_logo_attachment()]
    if notice.kind == 'attendee':
        from .attendee_emails import VARIABLES, saved_copy
        values = {'recipient_name': name, 'form_title': title}
        copy = saved_copy(target.form)
        subject = ' '.join(VARIABLES.sub(lambda match: values[match.group(1)], copy['subject']).splitlines())
        message = VARIABLES.sub(lambda match: values[match.group(1)], copy['body'])
    else:
        message = f'Hi {name},\n\n{message}'
    due = target.due_at.astimezone(ZoneInfo('Europe/London')).strftime('%d %B %Y at %H:%M UK time') if target.due_at else ''
    html = render_to_string('engagement_api/assignment_notice.html', {
        'title': title, 'message': message, 'link': link, 'due': due, 'logo_cid': email_azure.BRAND_LOGO_CID,
    })
    text = f'{message}\n\n{title}\n' + (f'Due {due}\n' if due else '') + f'\nOpen Feedback\n{link}'
    return subject[:255], text, html, []


def configured_origin(origin):
    parsed = urlsplit((origin or '').strip())
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ('', '/') or parsed.query or parsed.fragment
            or any(char.isspace() for char in parsed.netloc)):
        raise ValueError('Set FRONTEND_URL to the HTTPS LMS origin.')
    return f'{parsed.scheme}://{parsed.netloc}'


def _state(notice, state, reason='', *, at=None):
    notice.state = state
    notice.reason = reason
    notice.next_attempt_at = at or timezone.now()
    notice.save(update_fields=['state', 'reason', 'next_attempt_at', 'attempts', 'updated_at'])
    return state


def _retry(notice, reason):
    if notice.attempts >= MAX_ATTEMPTS:
        return _state(notice, 'failed', reason)
    return _state(notice, 'retry', reason, at=timezone.now() + timedelta(minutes=5 * 2 ** (notice.attempts - 1)))


def _recipient_account(subject_id, role):
    account = LoginAccount.objects.filter(subject_type=role, role=role, subject_id=subject_id, is_active=True).first()
    address = (account.email or '').strip() if account else ''
    try:
        validate_email(address)
    except ValidationError:
        return None, ''
    return account, address


def _already_completed(target):
    return FeedbackResponse.objects.filter(form_id=target.form.pk, status='completed', **target.response_scope).exists()


def _review_ready_for_mail(delivery, published_at, now):
    """Recheck the imported Review and any LMS continuation before reserving mail."""
    if not delivery.learner_id.isdecimal():
        return False
    with connection.cursor() as cursor:
        cursor.execute('''SELECT EXISTS (
            SELECT FROM "Learner".reviews r
            JOIN "Learner".learners p ON p.id=r.learner_id
            JOIN enrolment."Created_users" u ON u.id=%(learner)s AND (
                p.enrolment_id=u.id OR (p.enrolment_id IS NULL AND p.aptem_id>0
                    AND p.aptem_id::text=ltrim(trim(u.aptem_id),'0')))
            LEFT JOIN LATERAL (
                SELECT count(*) AS matches,
                    bool_and(i.learner_id=p.id AND i.status='completed'
                        AND i.completed_at BETWEEN %(published)s AND %(now)s) AS completed,
                    bool_and(i.learner_id=p.id AND i.status IN ('not-scheduled','scheduled')
                        AND i.meeting_intelligence->>'reopenCompletedAt' IS NULL) AS untouched
                FROM "Coach".coach_imported_review_instance i
                WHERE i.source_review_id=r.id OR (i.source_review_id IS NULL AND i.learner_id=p.id
                    AND i.event_key='imported-review:' || r.aptem_review_id)
            ) o ON true
            WHERE r.id=%(review)s AND r.aptem_review_id=%(aptem_review)s
              AND o.matches<=1 AND (o.completed OR ((o.matches=0 OR o.untouched)
                  AND r.status='Completed' AND r.completed_date BETWEEN %(published)s AND %(now)s))
        )''', dict(learner=int(delivery.learner_id), review=delivery.source_review_id,
                   aptem_review=delivery.aptem_review_id, published=published_at, now=now))
        return cursor.fetchone()[0]


def _general_notices():
    # Specialist workers recheck attendance or employer identity before retrying.
    return (FeedbackAssignmentNotice.objects
            .exclude(kind='delivery', reason__startswith='lecture:')
            .exclude(kind='review', reason__startswith='learner_review:')
            .exclude(kind='employer', reason__startswith=EMPLOYER_REVIEW_TAG))


def _send_one(identifier, *, start, base, configuration):
    with transaction.atomic():
        notice = _general_notices().select_for_update(skip_locked=True).filter(
            pk=identifier, state__in=PENDING_STATES, created_at__gte=start,
            next_attempt_at__lte=timezone.now(),
        ).first()
        if notice is None:
            return 'busy'
        target = _target(notice)
        now = timezone.now()
        if target is None:
            return _state(notice, 'skipped', 'assignment_unavailable')
        if target.available_at and target.available_at > now:
            return _state(notice, 'pending', 'not_open', at=target.available_at)
        if _already_completed(target):
            return _state(notice, 'skipped', 'already_completed')
        if target.review_delivery and not _review_ready_for_mail(target.review_delivery, target.form.published_at, now):
            return _state(notice, 'pending', 'review_not_completed', at=now + timedelta(minutes=15))
        role = 'employer' if notice.kind == 'employer' else 'learner'
        if role == 'learner' and (not settings.LEARNER_FEEDBACK_ENABLED
                                 or (target.form.form_type != 'post_lecture' and not settings.LEARNER_NON_LECTURE_FEEDBACK_ENABLED)):
            return _state(notice, 'pending', 'feature_unavailable', at=now + timedelta(hours=1))
        notice.attempts += 1
        account, address = _recipient_account(notice.subject_id, role)
        if account is None:
            return _retry(notice, 'recipient_email_unavailable')
        message = _message(notice, account, target, base)
        _state(notice, 'sending')

    # Persist the claim before contacting Graph. A process crash or unknown
    # acceptance outcome must never produce an automatic duplicate email.
    outcome, reason = _deliver_mail(address, message, configuration)
    return _retry(notice, reason) if outcome == 'retry' else _state(notice, outcome, reason)


def _deliver_mail(address, message, configuration, *, save_to_sent=False):
    subject, text, html, attachments = message
    try:
        sent, detail = email_azure.send_mail(
            to=address, subject=subject, text_body=text, html_body=html,
            sender_name='KBC Quality Support', sender_mailbox=QUALITY_MAILBOX, reply_to=QUALITY_MAILBOX,
            configuration=configuration, attachments=attachments, redact_logs=True, save_to_sent=save_to_sent,
        )
    except Exception:
        return 'uncertain', 'transport_outcome_unknown'
    if sent:
        return 'sent', ''
    match = re.match(r'^graph (4\d\d):', detail or '')
    if match and match[1] != '408':
        return 'retry', f'graph_{match[1]}'
    if (detail or '').startswith('not-configured:'):
        return 'retry', 'mail_not_configured'
    return 'uncertain', 'transport_outcome_unknown'


def dispatch_notices(*, origin, limit):
    start = activation_time()
    if start is None or start > timezone.now():
        return {'disabled': 1}
    base = configured_origin(origin)
    cfg = quality_mail_config()
    if not email_azure.is_configured(cfg):
        return {'mail_not_configured': 1}
    now = timezone.now()
    stalled = _general_notices().filter(
        state='sending', updated_at__lt=now - timedelta(minutes=15), created_at__gte=start,
    ).update(state='uncertain', reason='transport_outcome_unknown', updated_at=now)
    ids = list(_general_notices().filter(
        state__in=PENDING_STATES, next_attempt_at__lte=now, created_at__gte=start,
    ).order_by('next_attempt_at', 'pk').values_list('pk', flat=True)[:limit])
    result = Counter({'uncertain': stalled})
    for identifier in ids:
        try:
            state = _send_one(identifier, start=start, base=base, configuration=cfg)
        except DatabaseError:
            result['failed'] += 1
        else:
            result[state] += 1
    return dict(result)
