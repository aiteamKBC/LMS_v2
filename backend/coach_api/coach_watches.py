"""Use verified calendar occurrences to wake existing evidence jobs, never create a review."""
from datetime import timedelta
import json
import logging
from urllib.parse import unquote

from django.db import connection, transaction

from curriculum_api.graph_watches import owner_key, watch_call
from curriculum_api.lecture_notifications import fingerprint
from curriculum_api.lecture_subscriptions import _sync
from curriculum_api.recording_identities import microsoft_user, policy
from curriculum_api.recordings_external_policy import event_join_url
from curriculum_api.watch_health import WatchDeferred, WatchSchedule
from . import graph_delivery, graph_wakeup
from .models import CoachingRecordingJob
from .recordings_calendar_media import event_context
from .recordings_jobs import job_key, wake_claims

log = logging.getLogger(__name__)
PAGE = 4


def request_scan():
    try:
        with connection.cursor() as cursor:
            cursor.execute("""UPDATE "Coach".review_automation SET next_scan=now()
                WHERE singleton AND graph_on AND next_scan>now()""")
            if cursor.rowcount:
                graph_wakeup.notify('coach')
    except Exception as exc:
        log.warning('Calendar watches deferred to maintenance (%s).', type(exc).__name__)


# Both the watch and each wake must still match the currently indexed occurrence.
_SOURCE = """
    FROM "Coach".coaching_calendar_meeting m
    JOIN "Coach".coaching_calendar_index i ON i.key=m.snapshot_id
    LEFT JOIN "Feedback".coach_occurrence w ON w.event_hash=m.key
        AND w.owner_hash=encode(sha256(convert_to(i.owner_email,'UTF8')),'hex')
        AND w.link_hash=encode(sha256(convert_to(m.event#>>'{onlineMeeting,joinUrl}','UTF8')),'hex')
        AND w.starts_at=m.starts_at AND w.ends_at=m.ends_at
    WHERE m.event->>'watchEligible'='true' AND m.event->>'isCancelled'='false'
      AND m.event#>>'{onlineMeeting,joinUrl}' IS NOT NULL
      AND NOT EXISTS (SELECT FROM "Coach".coach_calendar_event r
          WHERE lower(r.owner_email)=i.owner_email AND r.graph_event_id=m.event->>'id'
            AND r.event_type IN ('mcr','progress-review'))
"""


def _owned(owner, event):
    organizer = ((event.get('organizer') or {}).get('emailAddress') or {}).get('address', '').casefold()
    if not organizer or not event_join_url(event) or event.get('isCancelled') or not event.get('watchEligible'):
        return False
    mailbox = microsoft_user(owner)
    if mailbox == owner:
        return organizer == owner
    return any(item['staff_email'].casefold() == owner and item['user_id'].casefold() == mailbox
               and item['email'].casefold() == organizer for item in policy().get('microsoft_identities', []))


def _subscribe(cursor, owner, event, url, now):
    from .recordings_calendar_sync import graph_target
    from .views import microsoft_graph_request
    if not _owned(owner, event):
        return '', graph_delivery.GRAPH_RECOVERY
    context = event_context(owner, event)
    base, _ = graph_target(context, event)
    meeting = unquote(base.rsplit('/', 1)[-1])
    key = fingerprint(meeting)
    binding = 'coach:' + key
    cursor.execute("""SELECT EXISTS (SELECT FROM "Feedback".lecture_subscriptions
        WHERE meeting_key=%s AND series_id<>%s) OR EXISTS (
        SELECT FROM curriculum.live_sessions WHERE online_meeting_id=%s AND status='active')""",
        [key, binding, meeting])
    if cursor.fetchone()[0]:
        return '', graph_delivery.GRAPH_RECOVERY
    schedule = WatchSchedule(now)
    for kind in ('calls', 'recordings', 'transcripts'):
        try:
            if kind == 'calls':
                if graph_delivery.calls_enabled():
                    watch_call(cursor, microsoft_graph_request, binding, event_join_url(event), url, now)
            else:
                _sync(cursor, microsoft_graph_request, binding, meeting, kind, url, now)
        except Exception as exc:
            schedule.observe(exc)
            if not isinstance(exc, WatchDeferred):
                log.warning('Coach %s watch deferred (%s).', kind, type(exc).__name__)
    return binding, schedule.seconds


def maintain_occurrences(cursor, url, now):
    from .recordings_api import _coaches
    cursor.execute("""DELETE FROM "Feedback".coach_occurrence WHERE ends_at<now()-interval '1 day'""")
    cursor.execute("""SELECT m.key,i.owner_email,m.event::text,m.starts_at,m.ends_at""" + _SOURCE + """
        AND m.starts_at<=%s AND m.ends_at>=%s AND (w.refresh_at IS NULL OR w.refresh_at<=now())
        ORDER BY m.starts_at,m.key LIMIT %s""",
        [now+timedelta(seconds=graph_delivery.GRAPH_RECOVERY, minutes=30), now-timedelta(hours=2), PAGE+1])
    rows = cursor.fetchall()
    if not rows:
        return
    active = {c['email'] for c in _coaches(active_only=True)}
    for identity, owner, raw, start, end in rows[:PAGE]:
        event = json.loads(raw)
        binding, seconds = '', graph_delivery.GRAPH_RECOVERY
        if owner in active:
            try:
                with graph_delivery.job_scope('watch', identity):
                    binding, seconds = _subscribe(cursor, owner, event, url, now)
            except Exception as exc:
                log.warning('Coach occurrence unavailable (%s).', type(exc).__name__)
                schedule = WatchSchedule(now)
                schedule.observe(exc)
                seconds = schedule.seconds
        cursor.execute("""INSERT INTO "Feedback".coach_occurrence
            (binding,owner_hash,event_hash,link_hash,starts_at,ends_at,refresh_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(owner_hash,event_hash) DO UPDATE
            SET binding=excluded.binding,link_hash=excluded.link_hash,starts_at=excluded.starts_at,
                ends_at=excluded.ends_at,refresh_at=excluded.refresh_at""",
            [binding, owner_key(owner), identity, owner_key(event['onlineMeeting']['joinUrl']),
             start, end, now+timedelta(seconds=seconds)])
    if len(rows) > PAGE:
        cursor.execute("""UPDATE "Coach".review_automation SET next_scan=now() WHERE singleton""")


def wake(value, now):
    if not graph_delivery.calendars_enabled():
        return 'disabled'
    with connection.cursor() as cursor:
        cursor.execute("""SELECT i.owner_email,m.event::text""" + _SOURCE + """
            AND w.binding=%s AND m.starts_at<=%s AND m.ends_at>=%s""",
            [value, now, now-timedelta(hours=6)])
        rows = cursor.fetchall()
    contexts = {}
    for owner, raw in rows:
        context = event_context(owner, json.loads(raw))
        for kind in ('attendance', 'evidence'):
            contexts[job_key(kind, context)] = context
    if not contexts:
        return 'expired'
    jobs = CoachingRecordingJob.objects.select_for_update().filter(pk__in=contexts).defer('result').order_by('pk')
    valid = [job for job in jobs if job.context == contexts[job.pk] and job.owner_email == job.context['owner']
             and job.kind in ('attendance', 'evidence') and job.pk == job_key(job.kind, job.context)]
    if any(job.state == 'running' for job in valid):
        return None
    changed = CoachingRecordingJob.objects.filter(pk__in=[job.pk for job in valid], state='idle',
        claim__isnull=True, lease_until__isnull=True).update(state='queued', next_run_at=now, updated_at=now)
    if changed:
        transaction.on_commit(wake_claims)
        graph_wakeup.notify('jobs')
    # Distinct outcome keeps ordinary meetings out of review feedback mail.
    return 'evidence' if valid else 'replaced'
