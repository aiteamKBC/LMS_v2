"""Deliver only verified, future lecture assignments from the LMS outbox."""
from collections import Counter
from datetime import timedelta
import logging
import os
import threading
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection, connections, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from login import email_azure
from .assignment_notice_worker import _deliver_mail, _retry, _state, configured_origin
from .lecture_attribution import ATTENDANCE, attribution_ready, process_pending
from .models import FeedbackAssignmentNotice
from .quality_tickets import TEST_FORM_TITLE_PATTERN
from .response_emails import quality_mail_config


logger = logging.getLogger(__name__)
TAG = 'lecture:'
LONDON = ZoneInfo('Europe/London')
_lock = threading.Lock()
_worker = None

# A shared lecture can have several curriculum module IDs. The occurrence,
# report and attendance row must all match the learner's assigned form.
ELIGIBLE = """
SELECT p.id, e.id, d.form_id, d.id, d.tutor_name, o.session_number, d.starts_at,
       lower(btrim(l."Email")), coalesce(p.due_date, f.due_date)
  FROM "Feedback".lecture_attribution t
  JOIN "Feedback".feedback_deliveries d ON d.id=t.delivery_id
  JOIN "Feedback".feedback_forms f ON f.id=d.form_id
  JOIN "Feedback".feedback_delivery_recipients p ON p.delivery_id=d.id
  JOIN curriculum.live_session_occurrences o ON o.id=d.occurrence_key
  JOIN curriculum.live_session_learner_attendance a
    ON a.occurrence_id=o.id AND a.id::text=p.attendance_reference
   AND a.attendance_report_id=o.attendance_report_id
  JOIN enrolment."Created_users" e ON e.id=CASE WHEN p.learner_id ~ '^[1-9][0-9]{0,17}$' THEN p.learner_id::bigint END
  JOIN login."Login_accounts" l ON l."Subject_id"=e.id AND l."Subject_type"='learner'
   AND l."Role"='learner' AND l."Is_active" AND coalesce(l."Password_hash",'')<>''
  JOIN "Feedback".lecture_mail_activation rollout ON rollout.enabled AND rollout.origin=%s
  LEFT JOIN "Feedback".assignment_notices n ON n.kind='delivery' AND n.source_id=p.id
   AND n.form_id=d.form_id AND n.subject_id=e.id
 WHERE d.starts_at>=rollout.starts_at AND p.assigned_at>=rollout.starts_at
   AND t.created_at>=rollout.starts_at AND f.title !~* %s
   AND (n.id IS NULL OR (n.state='retry' AND n.reason LIKE 'lecture:%%' AND n.next_attempt_at<=now()))
   AND t.state IN ('verified','confirmed') AND t.resolved_name=d.tutor_name
   AND d.attendance_source=%s
   AND d.attendance_reference=o.attendance_report_id AND btrim(o.attendance_report_id)<>''
   AND d.status='open' AND f.form_type='post_lecture' AND f.status='published'
   AND f.created_at<=d.starts_at AND (f.start_date IS NULL OR f.start_date<=now())
   AND (coalesce(p.due_date,f.due_date) IS NULL OR coalesce(p.due_date,f.due_date)>now())
   AND d.starts_at=o.scheduled_start AT TIME ZONE 'UTC'
   AND o.status='completed' AND o.actual_end AT TIME ZONE 'UTC'<=now()
   AND d.ends_at<=now() AND d.available_at<=now() AND d.starts_at<=now()
   AND p.revoked_at IS NULL AND p.public_claimed_at IS NULL
   AND lower(btrim(a.attendance_status))='present' AND e."Programme_status"='Active'
   AND lower(btrim(l."Email"))=lower(btrim(e."Email"))
   AND lower(btrim(l."Email"))=lower(btrim(a.learner_email))
   AND NOT EXISTS (SELECT 1 FROM enrolment."Staff_users" s
                    WHERE lower(btrim(s."Email"))=lower(btrim(l."Email")))
   AND NOT EXISTS (SELECT 1 FROM enrolment."Created_users" other
                    WHERE other.id<>e.id AND lower(btrim(other."Email"))=lower(btrim(l."Email")))
   AND NOT EXISTS (SELECT 1 FROM "Feedback".feedback_responses r
                    WHERE r.delivery_id=d.id AND r.learner_id=p.learner_id AND r.status='completed')
"""


def _candidates(origin, limit, recipient=None):
    params = [origin, TEST_FORM_TITLE_PATTERN, ATTENDANCE]
    if recipient is None:
        suffix = ' ORDER BY d.starts_at,p.id LIMIT %s'
        params.append(limit)
    else:
        # Recheck the same assignment under the recipient lock and serialise
        # competing processes. A paused rollout must prevent new claims.
        suffix = ' AND p.id=%s FOR UPDATE OF p SKIP LOCKED FOR SHARE OF rollout'
        params.append(recipient)
    with connection.cursor() as cursor:
        cursor.execute(ELIGIBLE + suffix, params)
        return cursor.fetchall()


def _message(origin, delivery, tutor, number, starts_at, due_at):
    date = starts_at.astimezone(LONDON).strftime('%d %B %Y at %H:%M')
    session = f'Session {number}' if number else 'Live session'
    name = ' '.join(tutor.split())
    subject = f'Feedback requested for {session} with {name} on {date} UK time'
    body = (
        f'Dear Learner,\n\nThank you for attending {session} with {name} on {date} UK time.\n\n'
        'We would be grateful if you could share your feedback on the teaching and session content. '
        'Your comments help us improve future sessions and the support we provide.\n\n'
        'Please select Open Feedback below and sign in to your learner account. '
        'If you have already submitted your feedback, thank you. No further action is needed.\n\n'
        'Kind regards,\nKent Business College Quality Team'
    )
    due = due_at.astimezone(LONDON).strftime('%d %B %Y at %H:%M UK time') if due_at else ''
    link = f'{origin}/learner/feedback/delivery/{delivery}'
    html = render_to_string('engagement_api/assignment_notice.html', {
        'title': 'Live Sessions Feedback', 'message': body, 'link': link,
        'due': due, 'logo_cid': email_azure.BRAND_LOGO_CID,
    })
    text = body + (f'\n\nDue {due}' if due else '') + f'\n\nOpen Feedback\n{link}'
    return subject[:255], text, html, []


def _send_one(origin, config, recipient):
    # A durable transaction makes it impossible to send on an uncommitted
    # claim. A timeout or lost worker must never trigger a second email.
    with transaction.atomic(durable=True):
        rows = _candidates(origin, 1, recipient)
        if len(rows) != 1:
            return 'unavailable'
        pk, learner, form, delivery, tutor, number, starts_at, email, due = rows[0]
        notice, created = FeedbackAssignmentNotice.objects.select_for_update().get_or_create(
            kind='delivery', source_id=pk, form_id=form, subject_id=learner,
            defaults={'reason': TAG + 'claim'},
        )
        if not created and not (notice.state == 'retry' and notice.reason.startswith(TAG)
                                and notice.next_attempt_at <= timezone.now()):
            return 'unavailable'
        try:
            validate_email(email)
        except ValidationError:
            return _state(notice, 'skipped', TAG + 'invalid_address')
        message = _message(origin, delivery, tutor, number, starts_at, due)
        notice.attempts += 1
        _state(notice, 'sending', TAG + 'claim')
    outcome, reason = _deliver_mail(email, message, config, save_to_sent=True)
    if outcome == 'retry':
        return _retry(notice, TAG + reason)
    return _state(notice, outcome, TAG + (reason or 'accepted'))


def dispatch(*, origin, limit=5, send=False):
    """Fail closed on an unactivated DB. Preview does not claim work or call mail."""
    if not settings.LEARNER_FEEDBACK_ENABLED or not attribution_ready():
        return {'disabled': 1}
    if not 1 <= limit <= 100:
        raise ValueError('Use a batch size between 1 and 100.')
    origin = configured_origin(origin)
    with connection.cursor() as cursor:
        cursor.execute("""SELECT enabled AND starts_at<=now() AND origin=%s
                          FROM "Feedback".lecture_mail_activation""", [origin])
        if cursor.fetchone() != (True,):
            return {'disabled': 1}
    ids = {row[0] for row in _candidates(origin, limit)}
    if not send:
        return {'eligible': len(ids)}
    now = timezone.now()
    count = Counter()
    count['uncertain'] = FeedbackAssignmentNotice.objects.filter(
        kind='delivery', state='sending', reason=TAG + 'claim', updated_at__lt=now - timedelta(minutes=15)
    ).update(state='uncertain', reason=TAG + 'transport_outcome_unknown', updated_at=now)
    if not ids:
        return dict(count)
    config = quality_mail_config()
    if not config or not email_azure.is_configured(config) or not email_azure.brand_logo_attachment():
        return {'mail_not_configured': 1, **count}
    for pk in sorted(ids):
        try:
            count[_send_one(origin, config, pk)] += 1
        except Exception as exc:
            logger.warning('Lecture notice processing failed (%s).', type(exc).__name__)
            count['failed'] += 1
    return dict(count)


def deployed():
    return bool(os.environ.get('ECS_CONTAINER_METADATA_URI_V4')
                and os.environ.get('FEEDBACK_QUALITY_TICKET_WORKER', '').lower() == 'true'
                and os.environ.get('FRONTEND_URL'))


def _loop():
    from . import lecture_clock
    from coach_api import graph_wakeup
    wake = threading.Event()
    listener = graph_wakeup.Listener(mail=wake.set).start()
    owner = uuid4()
    while deployed():
        delay = lecture_clock.MIN_MAIL_WAIT_SECONDS
        try:
            mode = lecture_clock.claim(owner)
            if mode == 'standby':
                # Keep the standby backoff if reading the deadlines fails.
                delay = graph_wakeup.RECOVERY_SECONDS if listener.connected.is_set() else 150
                delay = lecture_clock.idle_delay(standby=True)
                continue
            retry_soon = False
            try:
                from .learner_review_mail import tick
                tick(os.environ['FRONTEND_URL'])
            except Exception as exc:
                retry_soon = True
                logger.warning('Learner review mail will retry (%s).', type(exc).__name__)
            if mode == 'idle':
                if not retry_soon:
                    delay = lecture_clock.idle_delay()
                continue
            try:
                process_pending(limit=5)
            except Exception as exc:
                retry_soon = True
                logger.warning('Lecture matching will retry (%s).', type(exc).__name__)
            result = dispatch(origin=os.environ['FRONTEND_URL'], send=True)
            if mode == 'active':
                lecture_clock.finish(owner, result, retry_soon=retry_soon)
                delay = lecture_clock.idle_delay()
            if any(result.get(k) for k in ('failed', 'uncertain', 'mail_not_configured')):
                logger.warning('Lecture feedback email outcomes %s', result)
            elif result.get('sent') or result.get('retry'):
                logger.info('Lecture feedback email outcomes %s', result)
        except Exception as exc:
            logger.warning('Lecture dispatch will retry (%s).', type(exc).__name__)
        finally:
            connections.close_all()
            wake.wait(delay)
            wake.clear()
    listener.close()


def start_worker():
    """Start after fork, independently of traffic to the Feedback screens."""
    global _worker
    with _lock:
        if _worker is not None and _worker.is_alive():
            return
        try:
            worker = threading.Thread(target=_loop, name='lecture-feedback-mail', daemon=True)
            worker.start()
        except RuntimeError:
            logger.warning('Lecture feedback worker could not start. The next request will retry.')
        else:
            _worker = worker
