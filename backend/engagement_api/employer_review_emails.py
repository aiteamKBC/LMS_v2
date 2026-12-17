"""Opt-in Progress Review mail for verified managers, independent of learner mail."""
from collections import Counter
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import DatabaseError, connection, connections, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from coach_api.review_sources import ReviewIdentityConflict
from login import email_azure

from .assignment_notice_worker import EMPLOYER_REVIEW_TAG as TAG, _deliver_mail, _retry, _state, configured_origin
from .assignment_notices import activation_time
from .models import FeedbackAssignmentNotice
from .response_emails import quality_mail_config
from .review_feedback import _sync_review_feedback

# Web reconciliation may already have assigned the form. Also recover missed
# LMS callbacks and Aptem imports without acknowledging the learner outbox.
# A notice for this delivery is authoritative, including historical campaigns,
# unless this worker recorded a definite rejection and its retry is due.
_ELIGIBLE = '''
WITH sources AS (
    SELECT source_review_id FROM "Feedback".review_feedback_outbox WHERE requested_at >= %(start)s
    UNION
    SELECT coalesce(i.source_review_id, legacy.id)
    FROM "Coach".coach_imported_review_instance i
    LEFT JOIN "Learner".reviews legacy ON i.source_review_id IS NULL AND legacy.learner_id=i.learner_id
        AND i.event_key='imported-review:' || legacy.aptem_review_id
    WHERE i.status='completed' AND i.completed_at BETWEEN %(start)s AND %(now)s
    UNION
    SELECT source_review_id FROM "Feedback".feedback_employer_review_deliveries
    WHERE completed_at BETWEEN %(start)s AND %(now)s AND assigned_at >= %(start)s
), reviews AS (
    SELECT r.id, r.learner_id, r.aptem_review_id, r.review_data->>'aptem_learner_id' AS aptem_learner,
           least(r.completed_date, o.completed_at) AS completed,
           ((r.status='Completed' AND r.completed_date IS NOT NULL)
             OR (o.status='completed' AND o.completed_at IS NOT NULL)) AS finished,
           (o.id IS NULL OR (o.learner_id=r.learner_id AND o.status NOT IN ('in-progress','awaiting-signature')
             AND o.meeting_intelligence->>'reopenCompletedAt' IS NULL)) AS valid_overlay,
           count(*) OVER (PARTITION BY r.id) AS matches
    FROM sources s JOIN "Learner".reviews r ON r.id=s.source_review_id
    LEFT JOIN "Coach".coach_imported_review_instance o ON o.source_review_id=r.id OR
        (o.source_review_id IS NULL AND o.learner_id=r.learner_id AND o.event_key='imported-review:' || r.aptem_review_id)
    WHERE lower(trim(r.review_type)) IN ('progress review','progress review (+ skills radar)')
      AND lower(trim(coalesce(r.review_name,''))) <> 'gateway review'
      AND nullif(trim(r.aptem_review_id),'') IS NOT NULL
)
SELECT e.id AS manager, u.id AS learner, r.id AS review, d.id AS delivery, d.form_id, d.employer_id AS linked,
       lower(trim(a."Email")) AS address, a."Display_name" AS name,
       coalesce(a."Password_hash",'') <> '' AS activated
FROM reviews r
JOIN "Learner".learners p ON p.id=r.learner_id
JOIN enrolment."Created_users" u ON u.id=p.enrolment_id OR
    (p.enrolment_id IS NULL AND trim(u.aptem_id)=p.aptem_id::text)
JOIN enrolment."Employers" e ON e.id=u."Employer_id" AND e."Portal_role"='manager'
JOIN login."Login_accounts" a ON a."Subject_id"=e.id AND a."Subject_type"='employer' AND a."Role"='employer'
JOIN "LMS"."Aptem_users" m ON m."ID"::text=coalesce(nullif(ltrim(trim(u.aptem_id),'0'),''),p.aptem_id::text)
LEFT JOIN "Feedback".feedback_employer_review_deliveries d ON d.source_review_id=r.id
WHERE r.matches=1 AND r.finished AND r.valid_overlay AND r.completed BETWEEN %(start)s AND %(now)s
  AND lower(trim(u."Programme_status"))='active' AND lower(trim(m."Program-Status"))='active'
  AND m."ID">0 AND (p.aptem_id IS NULL OR p.aptem_id<=0 OR p.aptem_id=m."ID")
  AND (nullif(r.aptem_learner,'') IS NULL OR r.aptem_learner=m."ID"::text)
  AND (SELECT count(*) FROM "LMS"."Aptem_users" x WHERE x."ID"=m."ID")=1
  AND NOT EXISTS (SELECT FROM "LMS".non_active_users x WHERE x."ID"=m."ID")
  AND NOT EXISTS (SELECT FROM "Learner".learners x WHERE x.id<>p.id
                  AND (x.enrolment_id=u.id OR x.aptem_id=m."ID"))
  AND NOT EXISTS (SELECT FROM enrolment."Created_users" x WHERE x.id<>u.id
                  AND ltrim(trim(x.aptem_id),'0')=m."ID"::text)
  AND a."Is_active" AND (a."Locked_until" IS NULL OR a."Locked_until"<=%(now)s)
  AND lower(trim(a."Email"))=lower(trim(e."Email"))
  AND lower(trim(a."Email"))=lower(trim(u."Employer_email"))
  AND lower(trim(a."Email"))=lower(trim(m."ManagerEmail"))
  AND NOT EXISTS (SELECT FROM enrolment."Employers" x WHERE x.id<>e.id AND lower(trim(x."Email"))=lower(trim(a."Email")))
  AND NOT EXISTS (SELECT FROM enrolment."Created_users" x WHERE lower(trim(x."Email"))=lower(trim(a."Email")))
  AND NOT EXISTS (SELECT FROM login."Login_accounts" x WHERE x.id<>a.id AND
                  (lower(trim(x."Email"))=lower(trim(a."Email")) OR (x."Subject_type"='employer' AND x."Subject_id"=e.id)))
  AND EXISTS (SELECT FROM login."Invitations" i WHERE i."Account_id"=a.id
              AND lower(trim(i."Email"))=lower(trim(a."Email")) AND i."Sent_at"<=%(now)s AND i."Send_error" IS NULL
              AND (coalesce(a."Password_hash",'')<>'' OR (i."Used_at" IS NULL AND i."Expires_at">%(now)s)))
  AND (d.id IS NULL OR (d.learner_id=u.id::text AND d.aptem_review_id=r.aptem_review_id
       AND d.completed_at=r.completed AND d.assigned_at>=%(start)s
       AND (d.employer_id IS NULL OR (d.employer_id=e.id AND d.pending_reason=''
            AND lower(trim(d.employer_email))=lower(trim(a."Email"))))))
  AND EXISTS (SELECT FROM "Feedback".feedback_forms current_form
              WHERE current_form.form_type='post_progress_review_employer' AND current_form.is_current
                AND current_form.status='published' AND current_form.published_at<=r.completed
                AND (d.id IS NULL OR current_form.id=d.form_id)
                AND (current_form.start_date IS NULL OR current_form.start_date<=%(now)s)
                AND (current_form.due_date IS NULL OR current_form.due_date>=%(now)s))
  AND NOT EXISTS (SELECT FROM "Feedback".feedback_responses resp
                  WHERE resp.employer_review_delivery_id=d.id AND resp.status='completed')
  AND NOT EXISTS (SELECT FROM "Feedback".assignment_notices n WHERE n.kind='employer' AND n.source_id=d.id
                  AND NOT (n.state='retry' AND starts_with(n.reason,%(retry_prefix)s) AND n.next_attempt_at<=%(now)s
                           AND n.subject_id=e.id AND n.form_id=d.form_id))
'''


def _require_review_sources():
    # These identity mirrors are supplied by the installation, not by Django.
    # Fail before reserving notices or changing the state of an earlier batch.
    with connection.cursor() as cursor:
        cursor.execute('''
            SELECT schema_name, relation_name, field_name
            FROM (VALUES
                ('enrolment', 'Employers', 'Portal_role'),
                ('enrolment', 'Created_users', 'Employer_email'),
                ('LMS', 'Aptem_users', 'ManagerEmail'),
                ('LMS', 'Aptem_users', 'Program-Status'),
                ('LMS', 'non_active_users', 'ID'),
                ('Coach', 'coach_imported_review_instance', 'source_review_id'),
                ('Coach', 'coach_imported_review_instance', 'learner_id'),
                ('Learner', 'reviews', 'learner_id'),
                ('Feedback', 'review_feedback_outbox', 'requested_at'),
                ('Feedback', 'assignment_notices', 'reason'),
                ('Feedback', 'feedback_employer_review_deliveries', 'source_review_id')
            ) AS required(schema_name, relation_name, field_name)
            WHERE NOT EXISTS (
                SELECT 1 FROM information_schema.columns c
                WHERE c.table_schema = required.schema_name
                  AND c.table_name = required.relation_name AND c.column_name = required.field_name
            )
        ''')
        missing = ['.'.join(row) for row in cursor.fetchall()]
    if missing:
        raise ValueError('Employer review notices disabled. Missing required fields: ' + ', '.join(missing))


def _candidates(start, *, after=0, limit=25, manager=None):
    params = dict(start=start, now=timezone.now(), after=after, limit=limit, manager=manager, retry_prefix=TAG + ':')
    with connection.cursor() as cursor:
        if manager is None:
            cursor.execute('SELECT DISTINCT manager FROM (' + _ELIGIBLE + '''
                AND e.id>%(after)s) eligible ORDER BY manager LIMIT %(limit)s''', params)
            return [row[0] for row in cursor.fetchall()]
        cursor.execute(_ELIGIBLE + ' AND e.id=%(manager)s ORDER BY r.id', params)
        return [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]


def _message(rows, base):
    first = rows[0]
    name = ' '.join((first['name'] or '').split())
    if not name or '@' in name or len(name) > 110:
        name = 'Line Manager'
    links = [f"{base}/employers/{first['manager']}/feedback/{row['delivery']}" for row in rows]
    multiple = len(links) > 1
    subject = 'Your feedback on recent Progress Reviews' if multiple else 'Your feedback on the latest Progress Review'
    intro = (f'We would be grateful if you could complete these {len(links)} short feedback forms, one for each '
             'Progress Review.' if multiple else 'We would be grateful if you could share your views on your '
             'learner’s recent Progress Review.')
    note = '' if first['activated'] else (
        'Please open the separate invitation email we sent you and select ‘Set your password’. '
        'Once you have activated your account, return to this email to give your feedback. '
        'If you cannot find your invitation, please check your junk email folder or reply to us for help.')
    impact = 'Your feedback helps us improve the support we offer you and your ' + ('learners.' if multiple else 'learner.')
    html = render_to_string('engagement_api/employer_review_notice.html', {
        'name': name, 'intro': intro, 'impact': impact, 'note': note, 'links': links,
        'logo_cid': email_azure.BRAND_LOGO_CID,
    })
    text = '\n\n'.join(filter(None, [f'Dear {name},', intro, impact, note,
                                    'Please sign in to your employer account to give your feedback.',
                                    *links, 'Kind regards,\nQuality Support\nKent Business College']))
    return subject, text, html, []


def _claim(manager, start, base):
    # Serialise by employer, then commit the whole group before calling Graph.
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))", [f'employer-pr:{manager}'])
            if not cursor.fetchone()[0]:
                return None
        rows = _candidates(start, manager=manager)
        if not rows:
            return None
        address = rows[0]['address']
        validate_email(address)
        for row in rows:
            if not row['linked']:
                _sync_review_feedback(row['learner'], source_review_id=row['review'], employer=True)
        # Resolution can find a conflicting profile or a concurrent assignment.
        # Only claim reviewed rows that are now pinned to the same manager.
        checked = {row['review'] for row in rows}
        rows = [row for row in _candidates(start, manager=manager)
                if row['review'] in checked and row['linked'] == manager and row['address'] == address]
        if not rows:
            return None
        notices = []
        for row in rows:
            notice, created = FeedbackAssignmentNotice.objects.select_for_update().get_or_create(
                kind='employer', source_id=row['delivery'], form_id=row['form_id'], subject_id=manager,
                defaults={'state': 'sending', 'reason': TAG, 'attempts': 1},
            )
            if not created:
                if not (notice.state == 'retry' and notice.reason.startswith(TAG + ':')
                        and notice.next_attempt_at <= timezone.now()):
                    continue
                notice.attempts += 1
                _state(notice, 'sending', TAG)
            notices.append(notice)
        if not notices:
            return None
        claimed = {n.source_id for n in notices}
        return address, _message([row for row in rows if row['delivery'] in claimed], base), notices


def dispatch_batch(*, start, origin, limit, after=0, send=False):
    if (connection.vendor != 'postgresql' or timezone.is_naive(start) or start > timezone.now()
            or activation_time() is not None or connection.in_atomic_block):
        raise ValueError('Employer mode requires PostgreSQL, a valid cutoff and general mail disabled.')
    if any(connection.settings_dict[key] != connections['enrolment'].settings_dict[key]
           for key in ('HOST', 'PORT', 'NAME')):
        raise ValueError('The LMS and enrolment connections must point to the same database.')
    _require_review_sources()
    base = configured_origin(origin)
    config = quality_mail_config()
    if send and (not config or not email_azure.is_configured(config)):
        raise ValueError('The dedicated Quality mail configuration is required.')
    result = Counter()
    if send:
        result['uncertain'] = FeedbackAssignmentNotice.objects.filter(
            kind='employer', state='sending', reason=TAG, created_at__gte=start,
            updated_at__lt=timezone.now() - timedelta(minutes=15),
        ).update(state='uncertain', reason=TAG + ':stalled', updated_at=timezone.now())
    managers = _candidates(start, after=after, limit=limit)
    result['eligible_managers'] = len(managers)
    if send:
        for manager in managers:
            try:
                claim = _claim(manager, start, base)
                if not claim:
                    result['unavailable'] += 1
                    continue
                address, message, notices = claim
                outcome, reason = _deliver_mail(address, message, config, save_to_sent=True)
                states = set()
                with transaction.atomic():
                    for notice in notices:
                        if outcome == 'retry':
                            states.add(_retry(notice, TAG + ':' + reason))
                        else:
                            states.add(_state(notice, outcome, TAG if not reason else TAG + ':unknown'))
                result.update(states)
                result['forms'] += len(notices)
            except (DatabaseError, ReviewIdentityConflict, ValidationError):
                result['failed'] += 1
    return (managers[-1] if len(managers) == limit else 0), dict(result)
