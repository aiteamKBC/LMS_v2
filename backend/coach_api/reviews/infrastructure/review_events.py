"""Turn authenticated, meeting-scoped Graph hints into the existing Review checks."""
from datetime import datetime, timedelta
import logging
import os
import re

from django.db import connection, transaction
from django.utils import timezone

from curriculum_api.lecture_notifications import fingerprint
from curriculum_api.lecture_subscriptions import _sync, callback_url
from curriculum_api.watch_health import WatchDeferred, WatchSchedule
from coach_api import automatic_review_sessions as reviews, graph_delivery
from coach_api.migrated_session_scope import booking_fingerprint, booking_window
from coach_api.models import CoachingRecordingJob
from coach_api.recordings_jobs import ensure_jobs, job_key

log = logging.getLogger("coach_api.review_events")
BINDING = re.compile(r'review:([1-9][0-9]{0,17}):([0-9a-f]{64})')


def binding(record):
    return f'review:{record.pk}:{booking_fingerprint(record)}'


def installed(cursor):
    cursor.execute("""SELECT to_regclass('"Coach".review_automation') IS NOT NULL""")
    return cursor.fetchone()[0]


def _wake(value, now):
    if graph_delivery.enabled() and value.startswith('coach:'):
        from coach_api.coach_watches import wake
        return wake(value, now)
    match = BINDING.fullmatch(value)
    if not match:
        return 'invalid'
    record = reviews.eligible_bookings().filter(pk=int(match[1])).first()
    if not record or binding(record) != value:
        return 'replaced'
    start, end = booking_window(record)
    if not start or now > end + reviews.LOOKBACK:
        return 'expired'
    if now < start:
        return start if graph_delivery.enabled() else None
    context = reviews.job_context(record)
    key = job_key(reviews.KIND, context)
    ensure_jobs([(reviews.KIND, context)], background=True, include_result=False)
    # Do not acknowledge a notification during a live claim. The worker could
    # already have fetched the previous version of the Teams transcript.
    job = CoachingRecordingJob.objects.select_for_update().get(pk=key)
    if job.state == 'running' or (job.state == 'failed' and job.next_run_at and job.next_run_at > now):
        if graph_delivery.enabled() and job.state == 'failed':
            return job.next_run_at
        return None
    if job.context != context or job.kind != reviews.KIND:
        return 'replaced'
    if graph_delivery.enabled():
        from coach_api.recordings_calendar_media import calendar_context
        occurrence = calendar_context(context['owner'], record.graph_event_id, start, end)
        related = CoachingRecordingJob.objects.select_for_update().filter(
            pk__in=[job_key(kind, occurrence) for kind in ('attendance', 'evidence', 'review-evidence')],
            context=occurrence, owner_email=context['owner']).order_by('pk')
        # Keep the hint until a concurrent fetch finishes. Do not clear a backoff.
        if any(row.state == 'running' for row in related.defer('result')):
            return None
        related.filter(state='idle', claim__isnull=True, lease_until__isnull=True).update(
            state='queued', next_run_at=now, updated_at=now)
    CoachingRecordingJob.objects.filter(pk=key).update(state='queued', next_run_at=now, updated_at=now)
    from coach_api.recordings_jobs import wake_claims
    transaction.on_commit(wake_claims)
    return 'queued'


def drain(now):
    scheduled = graph_delivery.enabled()
    due = 'AND due_at<=now()' if scheduled else ''
    order = 'min(due_at),min(created_at),binding' if scheduled else 'binding'
    with connection.cursor() as cursor:
        cursor.execute(f"""SELECT binding FROM "Coach".review_events
            WHERE finished_at IS NULL {due} GROUP BY binding ORDER BY {order} LIMIT 40""")
        bindings = cursor.fetchall()
    for (value,) in bindings:
        keys = []
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f"""SELECT event_key FROM "Coach".review_events
                    WHERE binding=%s AND finished_at IS NULL {due} FOR UPDATE SKIP LOCKED""", [value])
                keys = [row[0] for row in cursor.fetchall()]
                result = _wake(value, now) if keys else None
                if scheduled and isinstance(result, datetime):
                    cursor.execute("""UPDATE "Coach".review_events SET due_at=%s
                        WHERE event_key=ANY(%s)""", [result, keys])
                elif result:
                    cursor.execute("""UPDATE "Coach".review_events SET finished_at=now(),outcome=%s
                        WHERE event_key=ANY(%s)""", [result, keys])
                    if result == 'queued' and scheduled:
                        from coach_api import graph_wakeup
                        cursor.execute("""UPDATE "Coach".review_automation SET next_mail=now()
                            WHERE singleton AND mail_from<=now() AND activated_at<=now() AND next_mail>now()""")
                        if cursor.rowcount:
                            graph_wakeup.notify('mail')
                elif keys and scheduled:
                    cursor.execute("""UPDATE "Coach".review_events SET due_at=now()+interval '1 minute'
                        WHERE event_key=ANY(%s)""", [keys])
        except Exception as exc:
            log.warning('Review notification retained for retry (%s)', type(exc).__name__)
            if keys and scheduled:
                with connection.cursor() as cursor:
                    cursor.execute("""UPDATE "Coach".review_events SET attempts=attempts+1,
                        due_at=now()+least(interval '4 hours',interval '2 minutes'*power(2,least(attempts,7)))
                        WHERE event_key=ANY(%s) AND finished_at IS NULL AND due_at<=now()""", [keys])


def _rebind(cursor, meeting, value):
    # A time change can retain the exact Teams meeting. Only the same
    # calendar row can replace its old binding, after target verification.
    match = BINDING.fullmatch(value)
    if not match:
        raise ValueError('Invalid review subscription binding.')
    key = fingerprint(meeting)
    cursor.execute("""SELECT DISTINCT series_id FROM "Feedback".lecture_subscriptions
        WHERE meeting_key=%s""", [key])
    owners = [row[0] for row in cursor.fetchall()]
    for owner in owners:
        previous = BINDING.fullmatch(owner)
        if not previous or previous[1] != match[1]:
            raise ValueError('Meeting no longer has a unique owner.')
    for owner in owners:
        if owner != value:
            cursor.execute("""UPDATE "Feedback".lecture_subscriptions SET series_id=%s
                WHERE meeting_key=%s AND series_id=%s""", [value, key, owner])


def _subscribe(cursor, record, url, now, *, schedule=None):
    from coach_api.actual_session_resolution import review_meeting_target
    from coach_api.shared.infrastructure.graph_client import microsoft_graph_request, get_graph_settings
    source = reviews.review_source(record)
    if not source:
        return 'unlinked'
    identity = {}
    _, error = review_meeting_target(record, identity_out=identity, native=bool(source.get('native')))
    target = identity.get('target')
    if (error or not target or target.booking_fingerprint != booking_fingerprint(record)
            or str(target.tenant_id).lower() != get_graph_settings()['tenant_id'].lower()):
        return 'unverified'
    # A changed or shared booking cannot inherit another meeting's subscription.
    current = reviews.eligible_bookings().filter(pk=record.pk).first()
    if not current or binding(current) != binding(record):
        return 'replaced'
    _rebind(cursor, target.online_meeting_id, binding(record))
    failed = deferred = False
    for kind in ('transcripts', 'recordings', 'calls'):
        try:
            if kind == 'calls':
                if graph_delivery.calls_enabled():
                    from curriculum_api.graph_watches import watch_call
                    watch_call(cursor, microsoft_graph_request, binding(record), target.join_url, url, now)
            else:
                _sync(cursor, microsoft_graph_request, binding(record), target.online_meeting_id, kind, url, now)
        except Exception as exc:
            if schedule is not None:
                schedule.observe(exc)
            if isinstance(exc, WatchDeferred):
                deferred = True
                continue
            failed = True
            log.warning('Review %s subscription needs retry (%s, status %s).',
                        kind, type(exc).__name__, getattr(exc, 'status_code', None))
    if failed:
        return 'retry'
    if deferred:
        return 'deferred'
    return 'watching'


def maintain(now):
    url = callback_url()
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Coach".review_automation SET next_scan=now()+%s * interval '1 minute'
            WHERE singleton AND graph_on AND next_scan<=now() RETURNING singleton""",
            [15 if graph_delivery.enabled() else 5])
        if not cursor.fetchone():
            return
        cursor.execute("""DELETE FROM "Coach".review_events WHERE finished_at<now()-interval '14 days'""")
        cursor.execute("""DELETE FROM "Coach".review_watch WHERE next_check<now()-interval '14 days'""")
        if graph_delivery.calendars_enabled():
            from coach_api.calendar_events import maintain_calendars
            maintain_calendars(cursor, url, now)
            if graph_delivery.enabled():
                from coach_api.coach_watches import maintain_occurrences
                try:
                    maintain_occurrences(cursor, url, now)
                except Exception as exc:
                    log.warning('Ordinary coach watches need retry (%s).', type(exc).__name__)
        if graph_delivery.calls_enabled() or graph_delivery.calendars_enabled():
            cursor.execute("""DELETE FROM "Feedback".graph_watches WHERE expires_at<now()-interval '1 day'""")
        cursor.execute("""SELECT binding FROM "Coach".review_watch WHERE next_check>now()""")
        waiting = {row[0] for row in cursor.fetchall()}
        rows = reviews.eligible_bookings().filter(scheduled_date__range=(
            timezone.localdate(now-timedelta(days=2)), timezone.localdate(now+timedelta(hours=48))
        )).order_by('scheduled_date', 'scheduled_time', 'pk')
        targets = []
        for record in rows.iterator(chunk_size=100):
            start, end = booking_window(record)
            if start and end + reviews.LOOKBACK >= now and start <= now+timedelta(hours=48) and binding(record) not in waiting:
                targets.append(record)
        # Prioritise bookings whose transcription has not started yet.
        targets.sort(key=lambda r: booking_window(r)[0] < now)
        for record in targets[:3]:
            key = binding(record)
            schedule = WatchSchedule(now)
            try:
                with graph_delivery.job_scope('watch', key):
                    status = _subscribe(cursor, record, url, timezone.now(), schedule=schedule)
            except Exception as exc:
                log.warning('Review subscription needs retry (%s)', type(exc).__name__)
                schedule.observe(exc)
                status = 'retry'
            delay = timedelta(hours=11 if graph_delivery.calls_enabled() else 12)
            if status != 'watching':
                delay = timedelta(seconds=schedule.seconds if graph_delivery.enabled() else 900)
            cursor.execute("""INSERT INTO "Coach".review_watch(binding,next_check,last_status)
                VALUES (%s,%s,%s) ON CONFLICT(binding) DO UPDATE SET
                next_check=excluded.next_check,last_status=excluded.last_status""", [key, now+delay, status])
        if len(targets)>3:
            cursor.execute("""UPDATE "Coach".review_automation SET next_scan=now() WHERE singleton""")


def tick():
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cursor:
        if not installed(cursor):
            return
        calendar_due = ('EXISTS (SELECT FROM "Feedback".calendar_hints WHERE due_at<=now())'
                        if graph_delivery.calendars_enabled() else 'false')
        due = 'AND due_at<=now()' if graph_delivery.enabled() else ''
        cursor.execute(f"""SELECT graph_on,next_scan<=now(),
            EXISTS (SELECT FROM "Coach".review_events WHERE finished_at IS NULL {due}),{calendar_due}
            FROM "Coach".review_automation
            WHERE singleton AND origin=%s""", [os.environ.get('FRONTEND_URL', '').rstrip('/')])
        flags = cursor.fetchone()
    if flags and flags[0]:
        now = timezone.now()
        if flags[2]:
            drain(now)
        if flags[3]:
            from coach_api.calendar_events import drain_calendars
            try:
                drain_calendars()
            except Exception as exc:
                log.warning('Calendar inbox retained for retry (%s)', type(exc).__name__)
                if flags[1]:
                    maintain(now)
                return 60
        if flags[1]:
            maintain(now)
        if graph_delivery.enabled():
            calendar = ('(SELECT min(due_at) FROM "Feedback".calendar_hints)'
                        if graph_delivery.calendars_enabled() else 'NULL')
            with connection.cursor() as cursor:
                cursor.execute(f"""SELECT extract(epoch FROM least(next_scan,{calendar},
                    (SELECT min(due_at) FROM "Coach".review_events WHERE finished_at IS NULL))-now())
                    FROM "Coach".review_automation WHERE singleton""")
                return max(1, float(cursor.fetchone()[0]))
    elif graph_delivery.enabled():
        return 900
