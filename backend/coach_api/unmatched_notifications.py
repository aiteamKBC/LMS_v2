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
from .completion_reminders import coach_owners, public_origin
from .models import UnmatchedAttendanceNotice as Notice, UnmatchedAttendanceSettings as Settings
from .unmatched_attendance import coach_modules, saved_session, review_payload
from .unmatched_sessions import review_targets

log = logging.getLogger(__name__)
DB = 'default'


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
            if not review_payload(session, mid, scopes[owner].get(mid, set())):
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
    intro = f'{title} — {when} (UK time). {len(payload["participants"])} participant(s) need identity review.'
    entries, lines = [], [intro, '']
    for person in payload['participants']:
        seconds = max(0, int(person.get('seconds') or 0))
        label = f'{person.get("name") or "Unnamed participant"} · {person.get("email") or "No reported email"} · {seconds // 60}m {seconds % 60}s'
        lines.append(label)
        entries.append(f'<tr><td style="padding:12px;border-bottom:1px solid #e8e0f0">{escape(label)}</td>'
                       f'<td><a href="{escape(url, quote=True)}">Review identity</a></td></tr>')
    instruction = 'Sign in to review. Link only an identity you have verified, to one of your learners assigned to this module. Other coaches with learners in this session may also receive this notice.'
    if preview:
        instruction = 'Test message sent only to this coach account. ' + instruction
        if local_preview:
            instruction += ' This test link opens your local development app; start it on this computer before opening the review.'
    lines.extend(['', instruction, url])
    html = (f'<div style="font-family:Arial,sans-serif;max-width:680px;color:#291342">'
            f'<h2>{escape(subject)}</h2><p>{escape(intro)}</p><table style="width:100%">'
            + ''.join(entries) + f'</table><p>{escape(instruction)}</p>'
            f'<p><a style="background:#5c2b89;color:white;padding:12px 18px;border-radius:8px;display:inline-block" href="{escape(url, quote=True)}">Review unmatched attendance</a></p></div>')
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
