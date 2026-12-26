"""Dedicated MCM and PR learner notices. All general assignment switches stay untouched."""
from datetime import timedelta
import logging
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from login import email_azure
from .assignment_notice_worker import _deliver_mail, _retry, _state, configured_origin
from .models import FeedbackAssignmentNotice
from .quality_tickets import TEST_FORM_TITLE_PATTERN
from .response_emails import quality_mail_config

log = logging.getLogger(__name__)
TAG = 'learner_review:'
ELIGIBLE = """
SELECT d.id, u.id AS uid, d.form_id, f.form_type, d.completed_at, f.due_date,
       lower(trim(a."Email")), d.source_review_id
FROM "Feedback".feedback_review_deliveries d
JOIN "Coach".review_automation cfg ON cfg.singleton AND cfg.origin=%s AND cfg.mail_from<=now()
JOIN "Feedback".feedback_forms f ON f.id=d.form_id
JOIN "Learner".reviews r ON r.id=d.source_review_id AND r.aptem_review_id=d.aptem_review_id
JOIN "Learner".learners p ON p.id=r.learner_id
JOIN enrolment."Created_users" u ON u.id=p.enrolment_id AND u.id::text=d.learner_id
JOIN login."Login_accounts" a ON a."Subject_id"=u.id AND a."Subject_type"='learner' AND a."Role"='learner'
LEFT JOIN "Feedback".assignment_notices n ON n.kind='review' AND n.form_id=f.id
    AND n.source_id=d.id AND n.subject_id=u.id
LEFT JOIN LATERAL (
    SELECT count(*) AS matches, bool_and(i.learner_id=p.id AND i.status='completed'
        AND i.completed_at<=now()) AS completed,
        bool_and(i.learner_id=p.id AND i.status IN ('not-scheduled','scheduled')
        AND i.meeting_intelligence->>'reopenCompletedAt' IS NULL) AS untouched
    FROM "Coach".coach_imported_review_instance i
    WHERE i.source_review_id=r.id OR (i.source_review_id IS NULL AND i.learner_id=p.id
        AND i.event_key='imported-review:' || r.aptem_review_id)
) o ON true
WHERE d.assigned_at BETWEEN cfg.mail_from AND now() AND cfg.activated_at<=now()
  AND (d.assigned_at<cfg.activated_at OR d.completed_at>=cfg.mail_from)
  AND d.completed_at<=now() AND d.completed_at>=f.published_at
  AND f.status='published' AND f.is_current AND f.title !~* %s
  AND (f.start_date IS NULL OR f.start_date<=now()) AND (f.due_date IS NULL OR f.due_date>now())
  AND lower(trim(coalesce(r.review_name,'')))<>'gateway review'
  AND ((f.form_type='post_mcm_review' AND lower(trim(r.review_type)) IN ('mcm','monthly coaching','monthly coaching meeting'))
    OR (f.form_type='post_progress_review' AND lower(trim(r.review_type)) IN ('progress review','progress review (+ skills radar)')))
  AND o.matches<=1 AND (o.completed OR ((o.matches=0 OR o.untouched)
    AND r.status='Completed' AND r.completed_date<=now()))
  AND nullif(trim(r.aptem_review_id),'') IS NOT NULL
  AND p.aptem_id>0 AND p.aptem_id::text=ltrim(trim(u.aptem_id),'0')
  AND (nullif(r.review_data->>'aptem_learner_id','') IS NULL OR r.review_data->>'aptem_learner_id'=p.aptem_id::text)
  AND lower(trim(u."Programme_status"))='active'
  AND NOT EXISTS (SELECT FROM "LMS".non_active_users x WHERE x."ID"=p.aptem_id)
  AND NOT EXISTS (SELECT FROM "Learner".learners x WHERE x.id<>p.id AND (x.enrolment_id=u.id OR x.aptem_id=p.aptem_id))
  AND a."Is_active" AND (a."Locked_until" IS NULL OR a."Locked_until"<=now())
  AND coalesce(a."Password_hash",'')<>'' AND lower(trim(a."Email"))=lower(trim(u."Email"))
  AND NOT EXISTS (SELECT FROM enrolment."Staff_users" x WHERE lower(trim(x."Email"))=lower(trim(a."Email")))
  AND NOT EXISTS (SELECT FROM enrolment."Created_users" x WHERE x.id<>u.id
                  AND (lower(trim(x."Email"))=lower(trim(a."Email")) OR ltrim(trim(x.aptem_id),'0')=p.aptem_id::text))
  AND NOT EXISTS (SELECT FROM login."Login_accounts" x WHERE x.id<>a.id
                  AND (lower(trim(x."Email"))=lower(trim(a."Email")) OR (x."Subject_type"='learner' AND x."Subject_id"=u.id)))
  AND NOT EXISTS (SELECT FROM "Feedback".feedback_responses x WHERE x.review_delivery_id=d.id AND x.status='completed')
  AND (n.id IS NULL OR (n.state='retry' AND n.reason LIKE 'learner_review:%%' AND n.next_attempt_at<=now()))
"""


def candidates(origin, *, learner=None, limit=4):
    with connection.cursor() as cursor:
        params = [origin, TEST_FORM_TITLE_PATTERN]
        if learner is None:
            cursor.execute('SELECT DISTINCT uid FROM (' + ELIGIBLE
                           + ') candidates ORDER BY uid LIMIT %s', [*params, limit])
            return [row[0] for row in cursor.fetchall()]
        cursor.execute(ELIGIBLE + ' AND u.id=%s ORDER BY d.id FOR UPDATE OF d', [*params, learner])
        return cursor.fetchall()


def _message(rows, origin):
    links = []
    for delivery, _, _, kind, completed, due, _, _ in rows:
        mcm = kind == 'post_mcm_review'
        title = 'Monthly Coaching Meeting' if mcm else 'Progress Review'
        section = 'monthly-coaching?view=all' if mcm else 'progress-reviews'
        date = completed.astimezone(ZoneInfo('Europe/London')).strftime('%d %B %Y')
        links.append(dict(title=f'{title} · {date}', link=f'{origin}/learner/feedback/review/{delivery}',
                          review_link=f'{origin}/learner/{section}',
                          due=due.astimezone(ZoneInfo('Europe/London')).strftime('%d %B %Y at %H:%M UK time') if due else ''))
    subject = 'Kent Business College | Your review feedback'
    body = (
        'Dear Learner,\n\nThank you for taking part in your review. We would value your feedback on the '
        'support you received and what we could improve.\n\nPlease sign in to your learner account '
        'to complete the feedback below. You can also view your reviews and any available summaries '
        'or presentations in the LMS.'
    )
    html = render_to_string('engagement_api/learner_review_notice.html', {
        'message': body, 'links': links, 'logo_cid': email_azure.BRAND_LOGO_CID,
    })
    text = body + '\n\n' + '\n\n'.join(
        f"{item['title']}\nOpen feedback: {item['link']}\nView reviews: {item['review_link']}"
        + (f"\nDue {item['due']}" if item['due'] else '') for item in links)
    return subject, text + '\n\nKent Business College Quality Support', html, []


def _send(learner, origin, config):
    with transaction.atomic(durable=True):
        rows = candidates(origin, learner=learner)
        if not rows or len({row[6] for row in rows}) != 1:
            return 'unavailable'
        address = rows[0][6]
        defer_until = None
        try:
            validate_email(address)
        except ValidationError:
            # Give staff time to correct the account without blocking later
            # recipients or consuming a delivery attempt.
            defer_until = timezone.now() + timedelta(days=1)
        claims, batch = [], []
        for row in rows:
            notice, created = FeedbackAssignmentNotice.objects.select_for_update().get_or_create(
                kind='review', source_id=row[0], form_id=row[2], subject_id=learner,
                defaults={'reason': TAG+'claim'})
            if not created and not (notice.state == 'retry' and notice.reason.startswith(TAG)
                                    and notice.next_attempt_at <= timezone.now()):
                continue
            if defer_until:
                _state(notice, 'retry', TAG+'invalid_address', at=defer_until)
                continue
            notice.attempts += 1
            _state(notice, 'sending', TAG+'claim')
            claims.append(notice)
            batch.append(row)
        if defer_until:
            return 'invalid_address'
        if not claims:
            return 'already_claimed'
        message = _message(batch, origin)
    # Never guess whether a timed-out provider accepted the message.
    state, reason = _deliver_mail(address, message, config, save_to_sent=True)
    with transaction.atomic():
        for claim in claims:
            if state == 'retry':
                _retry(claim, TAG+reason)
            else:
                _state(claim, state, TAG+(reason or 'accepted'))
    return state


def _discover(start, before, *, changed=None):
    # Supplement the post-commit overlay signal when an Aptem completion arrives
    # while the learner is offline. Never consume another worker's outbox.
    from .review_feedback import sync_review_feedback
    with connection.cursor() as cursor:
        cursor.execute("""SELECT p.enrolment_id, r.id
          FROM "Learner".reviews r JOIN "Learner".learners p ON p.id=r.learner_id
          LEFT JOIN "Feedback".feedback_review_deliveries d ON d.source_review_id=r.id
          WHERE d.id IS NULL AND p.enrolment_id IS NOT NULL
          AND (%s::bigint[] IS NULL OR r.id=ANY(%s::bigint[]))
          AND (%s::bigint IS NULL OR r.id<%s)
          AND lower(trim(r.review_type)) IN ('mcm','monthly coaching','monthly coaching meeting',
            'progress review','progress review (+ skills radar)')
          AND lower(trim(coalesce(r.review_name,'')))<>'gateway review'
          AND ((r.status='Completed' AND r.completed_date BETWEEN %s AND now()) OR EXISTS (
            SELECT FROM "Coach".coach_imported_review_instance o WHERE o.source_review_id=r.id
            AND o.learner_id=r.learner_id AND o.status='completed' AND o.completed_at BETWEEN %s AND now()))
          ORDER BY r.id DESC LIMIT 20""", [changed, changed, before, before, start, start])
        rows = cursor.fetchall()
    for learner, source in rows:
        try:
            sync_review_feedback(learner, source_review_id=source, include_employer=False)
        except Exception as exc:
            log.warning('Review assignment needs retry (%s)', type(exc).__name__)
    # Retry rejected rows on the next sweep, without blocking the rest.
    return rows[-1][1] if len(rows) == 20 else None


def tick(origin):
    from coach_api import graph_delivery
    from . import review_mail_clock
    if (connection.vendor != 'postgresql' or not settings.LEARNER_FEEDBACK_ENABLED
            or not settings.LEARNER_NON_LECTURE_FEEDBACK_ENABLED):
        return
    origin = configured_origin(origin)
    with connection.cursor() as cursor:
        cursor.execute("""SELECT to_regclass('"Coach".review_automation') IS NOT NULL""")
        if not cursor.fetchone()[0]:
            return
        incremental = graph_delivery.enabled()
        if incremental:
            claimed = review_mail_clock.claim(cursor, origin)
        else:
            cursor.execute("""UPDATE "Coach".review_automation SET next_mail=now()+interval '2 minutes',
                last_mail=now() WHERE singleton AND origin=%s AND mail_from<=now() AND activated_at<=now()
                AND next_mail<=now() RETURNING activated_at,next_discovery<=now(),discovery_before,last_mail""", [origin])
            claimed = cursor.fetchone()
        if not claimed:
            return
        if claimed[1]:
            changes = claimed[4] if incremental else None
            if changes is not None:
                _discover(claimed[0], None, changed=changes)
            else:
                before = _discover(claimed[0], claimed[2])
                cursor.execute("""UPDATE "Coach".review_automation SET discovery_before=%s,
                    next_discovery=now()+CASE WHEN %s::bigint IS NULL THEN interval '1 minute' * %s
                        ELSE interval '0' END WHERE singleton AND last_mail=%s""",
                    [before, before, graph_delivery.GRAPH_RECOVERY // 60 if incremental else 5, claimed[3]])
    FeedbackAssignmentNotice.objects.filter(kind='review', state='sending', reason=TAG+'claim',
        updated_at__lt=timezone.now()-timedelta(minutes=15)).update(
            state='uncertain', reason=TAG+'transport_outcome_unknown', updated_at=timezone.now())
    ids = candidates(origin)
    if not ids:
        if incremental:
            review_mail_clock.finish(claimed[3])
        return
    config = quality_mail_config()
    if not config or not email_azure.is_configured(config) or not email_azure.brand_logo_attachment():
        log.warning('Review feedback mail configuration unavailable.')
        return
    for learner in ids:
        result = _send(learner, origin, config)
        if result not in ('sent', 'unavailable', 'already_claimed'):
            log.warning('Review feedback mail outcome: %s', result)
    if len(ids) == 4:
        with connection.cursor() as cursor:
            cursor.execute("""UPDATE "Coach".review_automation SET next_mail=now() WHERE singleton""")
    elif incremental:
        review_mail_clock.finish(claimed[3])
