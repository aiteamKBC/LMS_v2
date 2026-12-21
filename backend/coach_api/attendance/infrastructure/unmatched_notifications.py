"""Durable per-session coach notices. An uncertain send is never auto-repeated."""
import logging
import os
from datetime import datetime, timezone as utc
from html import escape
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from login import email_azure
from learner_api.models import LearnerProfile
from learner_api.weekly_read_cache import weekly_read_scope
from learner_api.constants import ACCESS_COACH
from learner_api.models import StaffUser
from login.identity import accesses_for_staff
from coach_api.models import UnmatchedAttendanceNotice as Notice, UnmatchedAttendanceSettings as Settings
from coach_api.attendance.application.unmatched_sessions import coach_modules, saved_session, review_payload
from coach_api.attendance.application.unmatched_sessions import review_targets

log = logging.getLogger("coach_api.unmatched_notifications")
DB = 'default'


def coach_owners():
    owners = set()
    for staff in StaffUser.objects.only('email', 'access', 'access_extra'):
        if ACCESS_COACH in accesses_for_staff(staff) and staff.email:
            owners.add(staff.email.strip().lower())
    return owners


def public_origin(value):
    parsed = urlsplit(value)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Use the public HTTPS site origin without credentials, query or fragment.')
    if parsed.path not in ('', '/'):
        raise ValueError('Use the public site origin without a path.')
    return value.rstrip('/')


def instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return value.replace(tzinfo=utc.utc) if value and timezone.is_naive(value) else value


def eligible(session, starts_at, now):
    end = instant(session.get('endsAt'))
    return bool(session.get('reportReady') and session.get('unmatchedAttendance')
                and end and instant(starts_at) <= end <= now)


@weekly_read_scope()
def queue_series(series_id):
    settings = Settings.objects.using(DB).get(pk=1)
    now = timezone.now()
    targets = review_targets(series_id=series_id, since=settings.starts_at)
    owners = coach_owners()
    scopes = {}
    queued = 0
    groups = {}
    for target in targets:
        mid = target['moduleId']
        session = saved_session(series_id, target['sessionNumber'], mid)
        if not session or not eligible(session, settings.starts_at, now):
            continue
        ids = [c['learnerProfileId'] for c in session.get('attendanceCandidates', [])]
        recipients = {str(value or '').strip().casefold() for value in
                      LearnerProfile.objects.filter(pk__in=ids).values_list('coach_email', flat=True)} & owners
        for owner in sorted(recipients):
            if owner not in scopes:
                scopes[owner] = coach_modules(owner)
            payload = review_payload(session, mid, scopes[owner].get(mid, set()))
            if not payload or not payload['participants']:
                continue
            group = groups.setdefault((session['id'], owner), {'number': target['sessionNumber'], 'modules': set()})
            group['modules'].add(mid)
    for (occurrence_id, owner), group in groups.items():
        module_ids = sorted(group['modules'])
        notice, created = Notice.objects.using(DB).get_or_create(
            occurrence_id=occurrence_id, coach_email=owner,
            defaults={'series_id': series_id, 'session_number': group['number'], 'module_ids': module_ids})
        if not created:
            Notice.objects.using(DB).filter(pk=notice.pk, state='pending').update(module_ids=module_ids)
        queued += created
    return queued


def message(payload, origin, *, preview=False):
    parsed = urlsplit(origin)
    local_preview = (preview and parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1')
                     and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment
                     and parsed.path in ('', '/'))
    safe_origin = origin.rstrip('/') if local_preview else public_origin(origin)
    url = safe_origin + '/coach/attendance/unmatched?' + urlencode({
        'seriesId': payload['seriesId'], 'sessionNumber': payload['sessionNumber'], 'moduleId': payload['moduleId']})
    when = instant(payload['startsAt']).astimezone(ZoneInfo('Europe/London')).strftime('%d %b %Y, %H:%M')
    title = str(payload.get('title') or 'Lecture')
    subject = ('[TEST] ' if preview else '') + 'Attendance identities need your review'
    count = len(payload['participants'])
    count_label = f'{count} {"identity" if count == 1 else "identities"} to review'
    intro = f'{title} — {when} (UK time). {count_label}.'
    safe_url = escape(url, quote=True)
    entries, lines = [], [intro, '']
    for person in payload['participants']:
        seconds = max(0, int(person.get('seconds') or 0))
        name = str(person.get('name') or 'Unnamed participant')
        email = str(person.get('email') or 'No reported email')
        duration = f'{seconds // 60}m {seconds % 60}s in Teams'
        label = f'{name} · {email} · {duration}'
        lines.append(label)
        entries.append(
            '<tr><td style="padding:18px 0;border-bottom:1px solid #e9e3ef;vertical-align:top;overflow-wrap:anywhere;word-break:break-word">'
            f'<div style="font-size:15px;line-height:22px;font-weight:bold;color:#291342">{escape(name)}</div>'
            f'<div style="font-size:13px;line-height:21px;color:#675b76">{escape(email)}</div>'
            f'<div style="font-size:12px;line-height:20px;color:#675b76;padding-top:5px">{escape(duration)}</div></td>'
            '<td width="106" align="right" style="width:106px;padding:18px 0 18px 10px;border-bottom:1px solid #e9e3ef;vertical-align:top">'
            f'<a href="{safe_url}" style="font-size:13px;line-height:22px;font-weight:bold;color:#6332a0;text-decoration:underline">Review identity</a></td></tr>')
    instruction = 'Sign in to review identities confirmed as belonging to your learners in this module. Unconfirmed identities remain with Curriculum for review.'
    test_note = ''
    if preview:
        test_note = 'Test message for this coach account.'
        if local_preview:
            test_note += ' This test link opens your local development app; start it on this computer before opening the review.'
    lines.extend(['', instruction, 'Review session: ' + url])
    if test_note:
        lines.extend(['', test_note])
    preview_banner = (
        '<tr><td style="padding:12px 24px;background:#fff5dc;color:#705013;font-size:12px;line-height:19px">'
        f'<strong>TEST EMAIL</strong> &nbsp; {escape(test_note)}</td></tr>' if preview else '')
    html = (
        '<div lang="en" dir="ltr" style="margin:0;background:#f4f1f8;font-family:Arial,Helvetica,sans-serif;color:#291342">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="width:100%;background:#f4f1f8">'
        '<tr><td align="center" style="padding:24px 12px">'
        '<!--[if mso]><table role="presentation" width="640" cellspacing="0" cellpadding="0" border="0"><tr><td><![endif]-->'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="width:100%;max-width:640px;background:#ffffff;border:1px solid #e5ddef;border-radius:16px">'
        '<tr><td style="padding:24px;background:#39205b;border-radius:16px 16px 0 0">'
        '<div style="font-size:13px;line-height:20px;font-weight:bold;color:#e4d7f2">KENT BUSINESS COLLEGE</div>'
        '<h1 style="margin:12px 0 6px;font-size:26px;line-height:33px;color:#ffffff">Attendance needs review</h1>'
        '<p style="margin:0;font-size:14px;line-height:22px;color:#e4d7f2">Connect Teams participants to your learners.</p></td></tr>'
        + preview_banner +
        '<tr><td style="padding:24px">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="width:100%;background:#f7f4fb;border:1px solid #e9e1f2;border-radius:10px">'
        '<tr><td style="padding:18px;overflow-wrap:anywhere;word-break:break-word">'
        f'<div style="font-size:12px;line-height:18px;font-weight:bold;color:#6332a0">SESSION {escape(str(payload["sessionNumber"]))}</div>'
        f'<h2 style="margin:7px 0;font-size:19px;line-height:27px;color:#291342">{escape(title)}</h2>'
        f'<div style="font-size:13px;line-height:21px;color:#675b76">{escape(when)} &middot; UK time</div>'
        f'<div style="margin-top:12px;font-size:13px;line-height:21px;font-weight:bold;color:#705013">{escape(count_label)}</div>'
        '</td></tr></table>'
        '<h2 style="margin:26px 0 2px;font-size:16px;line-height:24px;color:#291342">Participants to review</h2>'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="width:100%;table-layout:fixed">'
        + ''.join(entries) + '</table>'
        '<p style="margin:22px 0 18px;font-size:14px;line-height:23px;color:#675b76">Open the session, check each identity, then choose the correct learner and select <strong>Link identity</strong>.</p>'
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>'
        '<td bgcolor="#6332a0" style="background:#6332a0;border-radius:8px;mso-padding-alt:14px 22px">'
        f'<a href="{safe_url}" style="display:inline-block;padding:14px 22px;border:1px solid #6332a0;border-radius:8px;font-size:15px;line-height:22px;font-weight:bold;color:#ffffff;text-decoration:none;mso-padding-alt:0">Review this session</a>'
        '</td></tr></table>'
        f'<p style="margin:20px 0 0;font-size:12px;line-height:20px;color:#675b76">{escape(instruction)}</p>'
        '</td></tr><tr><td style="padding:18px 24px;border-top:1px solid #e9e3ef;font-size:12px;line-height:20px;color:#675b76">'
        '<strong>KBC Learning Support</strong><br>Identity changes are made securely inside your coach workspace.'
        '</td></tr></table><!--[if mso]></td></tr></table><![endif]--></td></tr></table></div>')
    return dict(subject=subject, html_body=html, text_body='\n'.join(lines))


def deliver_pending(*, limit=20, series_ids=None, sender=None, origin=None):
    origin = public_origin(origin or os.environ.get('FRONTEND_URL', ''))
    if sender is None and not email_azure.is_configured():
        raise RuntimeError('Notification email is not configured.')
    query = Notice.objects.using(DB).filter(state='pending')
    if series_ids:
        query = query.filter(series_id__in=series_ids)
    ids = list(query.order_by('created_at', 'id').values_list('id', flat=True)[:max(1, min(limit, 100))])
    sent = 0
    owners = coach_owners()
    for notice_id in ids:
        # Read and recheck current membership before claiming a send. A read
        # failure leaves the notice pending and cannot accidentally send it.
        notice = query.filter(pk=notice_id).first()
        if notice is None:
            continue
        with weekly_read_scope():
            modules = coach_modules(notice.coach_email) if notice.coach_email in owners else {}
            payloads = []
            for mid in notice.module_ids:
                allowed = modules.get(mid, set())
                session = saved_session(notice.series_id, notice.session_number, mid) if allowed else None
                payload = review_payload(session, mid, allowed) if session else None
                if payload and payload['reportReady'] and payload['participants']:
                    payloads.append(payload)
        if not payloads:
            query.filter(pk=notice_id).update(state='cancelled', error_code='no_current_review')
            continue
        bodies = [message(payload, origin) for payload in payloads]
        body = {'subject': bodies[0]['subject'], 'html_body': '<hr>'.join(item['html_body'] for item in bodies),
                'text_body': '\n\n'.join(item['text_body'] for item in bodies)}
        with transaction.atomic(using=DB):
            claimed = Notice.objects.using(DB).filter(pk=notice_id, state='pending').update(
                state='sending', attempted_at=timezone.now(), error_code='')
        if not claimed:
            continue
        # Once a transport attempt starts, retries must be manually reconciled:
        # a network timeout can happen after Microsoft accepted the message.
        try:
            accepted, _ = (sender or email_azure.send_mail)(to=notice.coach_email, **body,
                sender_name='KBC Learning Support', save_to_sent=True, redact_logs=True)
        except Exception:
            accepted = False
        Notice.objects.using(DB).filter(pk=notice_id, state='sending').update(
            state='sent' if accepted else 'failed', sent_at=timezone.now() if accepted else None,
            error_code='' if accepted else 'delivery_requires_review')
        if not accepted:
            log.warning('Unmatched attendance email needs delivery review notice=%s', notice_id)
        sent += bool(accepted)
    return sent


def sync_series(series_id):
    """Best effort notification work cannot change the meeting sync verdict."""
    try:
        queue_series(series_id)
        deliver_pending(series_ids=[series_id])
    except Exception as error:
        log.warning('Unmatched attendance notification pending (%s)', type(error).__name__)
