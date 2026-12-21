"""Turn authenticated, meeting-scoped Graph hints into the existing Review checks."""
from datetime import timedelta
import logging
import os
import re

from django.db import connection, transaction
from django.utils import timezone

from curriculum_api.lecture_notifications import fingerprint
from curriculum_api.lecture_subscriptions import _sync, callback_url
from coach_api import automatic_review_sessions as reviews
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
        return None
    context = reviews.job_context(record)
    key = job_key(reviews.KIND, context)
    ensure_jobs([(reviews.KIND, context)], background=True, include_result=False)
    # Do not acknowledge a notification during a live claim. The worker could
    # already have fetched the previous version of the Teams transcript.
    job = CoachingRecordingJob.objects.select_for_update().get(pk=key)
    if job.state == 'running' or (job.state == 'failed' and job.next_run_at and job.next_run_at > now):
        return None
    if job.context != context or job.kind != reviews.KIND:
        return 'replaced'
    CoachingRecordingJob.objects.filter(pk=key).update(state='queued', next_run_at=now, updated_at=now)
    return 'queued'


def drain(now):
    with connection.cursor() as cursor:
        cursor.execute("""SELECT DISTINCT binding FROM "Coach".review_events
            WHERE finished_at IS NULL ORDER BY binding LIMIT 40""")
        bindings = cursor.fetchall()
    for (value,) in bindings:
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("""SELECT event_key FROM "Coach".review_events
                    WHERE binding=%s AND finished_at IS NULL FOR UPDATE SKIP LOCKED""", [value])
                keys = [row[0] for row in cursor.fetchall()]
                result = _wake(value, now) if keys else None
                if result:
                    cursor.execute("""UPDATE "Coach".review_events SET finished_at=now(),outcome=%s
                        WHERE event_key=ANY(%s)""", [result, keys])
        except Exception as exc:
            log.warning('Review notification retained for retry (%s)', type(exc).__name__)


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


def _subscribe(cursor, record, url, now):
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
    for kind in ('transcripts', 'recordings'):
        _sync(cursor, microsoft_graph_request, binding(record), target.online_meeting_id, kind, url, now)
    return 'watching'


def maintain(now):
    url = callback_url()
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Coach".review_automation SET next_scan=now()+interval '5 minutes'
            WHERE singleton AND graph_on AND next_scan<=now() RETURNING singleton""")
        if not cursor.fetchone():
            return
        cursor.execute("""DELETE FROM "Coach".review_events WHERE finished_at<now()-interval '14 days'""")
        cursor.execute("""DELETE FROM "Coach".review_watch WHERE next_check<now()-interval '14 days'""")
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
            try:
                status = _subscribe(cursor, record, url, timezone.now())
            except Exception as exc:
                log.warning('Review subscription needs retry (%s)', type(exc).__name__)
                status = 'retry'
            delay = timedelta(hours=12) if status == 'watching' else timedelta(minutes=15)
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
        cursor.execute("""SELECT graph_on, next_scan<=now() FROM "Coach".review_automation
            WHERE singleton AND origin=%s""", [os.environ.get('FRONTEND_URL', '').rstrip('/')])
        flags = cursor.fetchone()
    if flags and flags[0]:
        now = timezone.now()
        drain(now)
        if flags[1]:
            maintain(now)
