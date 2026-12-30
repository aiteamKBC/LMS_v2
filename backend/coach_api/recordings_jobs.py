"""Durable background jobs. HTTP paths enqueue/read; Microsoft I/O runs in workers."""
from datetime import timedelta
from hashlib import sha256
import json
import logging
import os
import sys
import threading
import uuid
from time import monotonic
from types import SimpleNamespace

from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections, transaction, router, connections
from django.db.models import Q, F, Case, When, Value, IntegerField, DateTimeField, Count, Max, Min
from django.utils import timezone

from . import graph_delivery as delivery, graph_wakeup
from .models import CoachingRecordingJob
from .recordings_calendar import _event_instant, _instant
from .recordings_calendar_media import calendar_key, calendar_record, event_context, attendance_rows
from .recordings_errors import IncompleteCalendar, MissingReviewOccurrence, calendar_failure, evidence_failure
from curriculum_api.recording_backoff import provider_delay, retry_delay

log = logging.getLogger(__name__)
_lock = threading.Lock()
_threads = []
_stop = threading.Event()
_wake = threading.Event()
_listening = threading.Event()
_signals = []


class _JobDeadlines:
    """Share a single bounded due-window read across the four threads in this process."""
    def __init__(self):
        self.lock = threading.Lock()
        self.generation = object()
        self.loaded = None
        self.expires = 0

    def invalidate(self):
        # A signal during the SELECT must not be masked by its older result.
        self.generation = object()

    def wait(self, kinds):
        with self.lock:
            generation = self.generation
            if generation is not self.loaded or monotonic() >= self.expires:
                now = timezone.now()
                end = now + timedelta(seconds=graph_wakeup.RECOVERY_SECONDS)
                rows = CoachingRecordingJob.objects.filter(
                    kind__in=tuple(METADATA_JOB_CAPS), next_run_at__lte=end)
                # Use the durable deadline, respecting a running job's unexpired lease.
                ready = Case(When(state='running', lease_until__gt=F('next_run_at'), then=F('lease_until')),
                             default=F('next_run_at'), output_field=DateTimeField())
                self.due = dict(rows.values('kind').annotate(first=Min(ready)).values_list('kind', 'first'))
                self.horizon = end
                self.expires = monotonic() + 2
                self.loaded = generation
            first = min([self.horizon] + [self.due[kind] for kind in kinds if kind in self.due])
            return max(0, min(graph_wakeup.RECOVERY_SECONDS, (first - timezone.now()).total_seconds()))


_deadlines = _JobDeadlines()


def wake_claims():
    _deadlines.invalidate()
    _wake.set()
    for signal in tuple(_signals):
        signal.set()


def _claim_wait(kinds):
    """One deadline read while idle. Cross-process signals interrupt the wait."""
    if os.environ.get('LMS_IDLE_COALESCE', '').lower() == 'true':
        return _deadlines.wait(kinds)
    due = CoachingRecordingJob.objects.filter(kind__in=kinds, next_run_at__isnull=False
        ).order_by('next_run_at').values_list('next_run_at', flat=True).first()
    if due is None:
        return graph_wakeup.RECOVERY_SECONDS
    return max(0, min(graph_wakeup.RECOVERY_SECONDS, (due-timezone.now()).total_seconds()))


ACCOUNT_FAILURES = ('calendar_not_found', 'calendar_mailbox_unavailable', 'calendar_access_denied')
HISTORICAL_FAILURES = frozenset({
    'evidence_occurrence_changed', 'evidence_external_tenant', 'evidence_meeting_unresolved',
    'evidence_request_rejected',
})
METADATA_JOB_CAPS = {'calendar': 1, 'evidence': 2, 'attendance': 1, 'review-link': 1, 'review-session': 1, 'review-evidence': 1}


def job_key(kind, context):
    return kind + ':' + sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()


def account_failures(owners, now):
    """A failed mailbox belongs to an account, not each visited date window."""
    if not owners:
        return {}
    blocked = {}
    failures = list(CoachingRecordingJob.objects.filter(kind='calendar', owner_email__in=owners,
        state='failed', retryable=False, attempts__gt=0, error_code__in=ACCOUNT_FAILURES, next_run_at__gt=now
        ).order_by('-updated_at').values('owner_email', 'error_code', 'next_run_at', 'updated_at'))
    if not failures:
        return blocked
    successes = dict(CoachingRecordingJob.objects.filter(kind='calendar', owner_email__in={row['owner_email'] for row in failures})
        .values('owner_email').annotate(latest=Max('last_success_at')).values_list('owner_email', 'latest'))
    for row in failures:
        success = successes.get(row['owner_email'])
        if success is None or success < row['updated_at']:
            blocked.setdefault(row['owner_email'], row)
    return blocked


def ensure_jobs(items, *, refresh=False, include_result=True, background=False, due=None):
    now = timezone.now()
    rows = [CoachingRecordingJob(key=job_key(item[0], item[1]), kind=item[0], owner_email=item[1]['owner'],
        context=item[1], result=item[2] if len(item) > 2 else {}, next_run_at=due(item[1]) if due else now,
        state='idle' if background else 'queued') for item in items]
    if not rows:
        return {}
    existing = {}
    if not refresh and (not include_result or graph_wakeup.enabled()):
        # Calendar polls need current state, but an existing job needs neither
        # another conflict INSERT nor the account-failure lookup for new jobs.
        # Keep this uncached so worker progress and errors remain visible.
        found = CoachingRecordingJob.objects.filter(key__in=[row.key for row in rows])
        existing = {row.key: row for row in (found if include_result else found.defer('result'))}
        if len(existing) == len({row.key for row in rows}):
            if not (delivery.enabled() and background):
                _wake.set()
                start_workers()
            return existing
        if delivery.enabled():
            rows = [row for row in rows if row.key not in existing]
    blocked = account_failures({row.owner_email for row in rows if row.kind == 'calendar'}, now) if not refresh else {}
    for row in rows:
        failure = blocked.get(row.owner_email) if row.kind == 'calendar' else None
        if failure:
            row.state, row.error_code, row.retryable = 'failed', failure['error_code'], False
            row.next_run_at = failure['next_run_at']
    # Only new windows inherit the pause. Existing queued manual retries must
    # survive ordinary browser polls while waiting for a worker to claim them.
    CoachingRecordingJob.objects.bulk_create(rows, ignore_conflicts=True)
    keys = [row.key for row in rows]
    if refresh:
        # The last partial snapshot stays partial until a complete read replaces it.
        warning = Case(When(kind='calendar', error_code='calendar_incomplete', then=F('error_code')),
                       default=Value(''))
        CoachingRecordingJob.objects.filter(key__in=keys).exclude(state='running').update(
            state='queued', next_run_at=now, error_code=warning, retryable=True, updated_at=now)
    wake_claims()
    start_workers()
    found = CoachingRecordingJob.objects.filter(key__in=keys)
    if graph_wakeup.enabled():
        graph_wakeup.notify('jobs', using=router.db_for_write(CoachingRecordingJob) or 'default')
    if not include_result:
        found = found.defer('result')
    existing.update((row.key, row) for row in found)
    return existing


def cached_results(rows, field):
    """Batch cache immutable last-success data; always read live job state first."""
    namespace = sha256(json.dumps(settings.DATABASES, sort_keys=True, default=str).encode()).hexdigest()[:24]
    keys = {row['key']: f'coach-snapshot:v2:{namespace}:{field}:{row["key"]}:{row["last_success_at"].isoformat()}'
            for row in rows if row['last_success_at']}
    try:
        saved = cache.get_many(list(keys.values()))
    except Exception:
        saved = {}
        log.warning('Coaching snapshot cache unavailable; reading durable snapshots.')
    missing = [key for key, cache_key in keys.items() if cache_key not in saved]
    if missing:
        if field == 'media':
            fresh = {keys[row['key']]: {'artifacts': row['result__artifacts'] or [], 'noTeams': row['result__noTeams'] is True}
                for row in CoachingRecordingJob.objects.filter(key__in=missing).values('key', 'result__artifacts', 'result__noTeams')}
        else:
            fresh = {keys[row['key']]: row['value'] or [] for row in CoachingRecordingJob.objects.filter(key__in=missing)
                     .annotate(value=F(f'result__{field}')).values('key', 'value')}
        saved.update(fresh)
        try:
            cache.set_many(fresh, timeout=300)
        except Exception:
            log.warning('Coaching snapshot cache unavailable; durable snapshots retained.')
    return {row['key']: saved.get(keys.get(row['key']), {} if field == 'media' else []) for row in rows}


def evict_media(row):
    namespace = sha256(json.dumps(settings.DATABASES, sort_keys=True, default=str).encode()).hexdigest()[:24]
    if row.last_success_at:
        try:
            cache.delete(f'coach-snapshot:v2:{namespace}:media:{row.key}:{row.last_success_at.isoformat()}')
        except Exception:
            log.warning('Coaching media cache invalidation failed; the durable result remains saved.')


def calendar_snapshots(coaches, start, end, *, refresh=False):
    # A saved month also serves its day/week views, without another Graph scan.
    covering = {}
    for row in CoachingRecordingJob.objects.filter(kind='calendar', owner_email__in=[row['email'] for row in coaches],
            last_success_at__isnull=False, context__start__lte=start.isoformat(), context__end__gte=end.isoformat()
            ).order_by('-last_success_at').defer('result'):
        covering.setdefault(row.owner_email, row)
    items = [('calendar', covering[row['email']].context if row['email'] in covering else
              {'owner': row['email'], 'start': start.isoformat(), 'end': end.isoformat()}) for row in coaches]
    saved = {row.key: row for row in covering.values()}
    keys = [job_key(kind, context) for kind, context in items]
    if not refresh and keys and all(key in saved for key in keys):
        # The coverage query already read current state, errors and due times.
        # Reuse those request-local rows; every later poll still reads the DB.
        jobs = {key: saved[key] for key in keys}
        _wake.set()
        start_workers()
    else:
        jobs = ensure_jobs(items, refresh=refresh, include_result=False)
    from .recordings_index import indexed_calendars
    events = indexed_calendars(jobs.values(), start, end)
    missing = [{'key': row.key, 'last_success_at': row.last_success_at}
               for row in jobs.values() if row.key not in events]
    if missing:
        # Rolling backfill can use the retained complete source snapshot. An
        # absent/stale index never becomes a fabricated successful empty view.
        events.update(cached_results(missing, 'events'))
    now = timezone.now()
    # Foreground calendar navigation must not sit behind an old evidence backlog.
    priorities = list(jobs)
    if len(coaches) == 1:
        priorities.extend(job_key('evidence', event_context(row.owner_email, event))
                          for row in jobs.values() for event in events[row.key])
    CoachingRecordingJob.objects.filter(key__in=priorities, next_run_at__lte=now).exclude(state='running').update(updated_at=now)
    if refresh:
        # An explicit retry also renews evidence whose provider/storage failure
        # may have been repaired since the last attempt. Identity stays stable.
        ensure_jobs([('evidence', event_context(row.owner_email, event), {'event': event})
                     for row in jobs.values() for event in events[row.key]
                     if not event.get('isCancelled') and _instant(event_context(row.owner_email, event)['start']) <= timezone.now()], refresh=True)
    result = []
    for kind, context in items:
        job = jobs[job_key(kind, context)]
        pending = job.state in ('queued', 'running') or bool(job.next_run_at and job.next_run_at <= timezone.now())
        from .recordings_retained import retained_events
        visible = retained_events(job.owner_email, start, end, events[job.key]) if job.last_success_at else None
        result.append({'events': visible,
            'pending': pending, 'error': {'code': job.error_code, 'retryable': job.retryable} if job.error_code else None,
            'syncedAt': job.last_success_at.isoformat() if job.last_success_at else None})
    return result


def evidence_jobs(contexts):
    keyed = {job_key('evidence', context): context for context in contexts}
    keys = list(keyed)
    if not keys:
        return {}
    # Calendar polling needs file availability, not every participant/report.
    rows = list(CoachingRecordingJob.objects.filter(key__in=keys).values('key', 'state', 'error_code', 'next_run_at', 'last_success_at'))
    files = cached_results(rows, 'media')
    return {calendar_key(keyed[row['key']]): SimpleNamespace(context=keyed[row['key']], state=row['state'],
        error_code=row['error_code'], next_run_at=row['next_run_at'], last_success_at=row['last_success_at'],
        result={'artifacts': files[row['key']].get('artifacts', []), 'noTeams': files[row['key']].get('noTeams', False)}) for row in rows}


def source_summary(job):
    """Retain historical Microsoft playback and project new verified Bunny media."""
    files = {}
    for artifact in (job.result.get('artifacts', []) if job else []):
        if artifact.get('artifact_type', 'recording') != 'recording':
            continue
        identity = artifact['graph_artifact_id']
        available = artifact.get('sourceAvailable') is True
        files[identity] = {'id': identity, 'startsAt': artifact.get('created_datetime'), 'endsAt': artifact.get('end_datetime'),
            'state': 'ready' if available else 'unavailable', 'source': 'microsoft'}
        saved = artifact.get('lmsBunnyRecording')
        if saved:
            files[identity].update(state=saved.get('state', 'pending'), source='bunny')
    rows = list(files.values())
    ready = sum(row['state'] == 'ready' for row in rows)
    state = ('ready' if ready else 'pending' if any(row['state'] == 'pending' for row in rows)
             else 'failed' if any(row['state'] == 'failed' for row in rows)
             else 'unavailable' if rows or (job and job.error_code) else 'pending')
    checked = getattr(job, 'last_success_at', None)
    check = {'state': 'failed' if job and job.error_code else 'complete' if checked else 'pending',
             'checkedAt': checked.isoformat() if checked else None}
    if check['state'] == 'failed':
        check['errorCode'] = job.error_code
    if check['state'] == 'complete' and not rows:
        # An empty successful provider response is not an unfinished discovery,
        # nor proof that no recording was ever made. Keep the playback contract.
        check['reason'] = 'no-teams-link' if job.result.get('noTeams') else 'no-recordings-returned'
    return {'state': state,
            'readyCount': ready, 'recordings': rows, 'check': check}


def source_details(record, *, discover=False):
    """Read saved evidence; an authorised detail view may enqueue one started occurrence."""
    from .recordings_media import session_window
    from .recordings_calendar_media import calendar_context
    start, end = session_window(record)
    if not start or not end or not getattr(record, 'graph_event_id', None):
        return None
    context = calendar_context(record.owner_email, record.graph_event_id, start, end)
    job = CoachingRecordingJob.objects.filter(key=job_key('evidence', context)).first()
    if job is None and discover and start <= timezone.now():
        job = ensure_jobs([('evidence', context)]).get(job_key('evidence', context))
    return job


def queue_attendance(record):
    """Called only after authorization when the user opens one meeting."""
    from .recordings_media import session_window
    from .recordings_calendar_media import calendar_context
    start, end = session_window(record)
    if not start or not end or not getattr(record, 'graph_event_id', None) or start > timezone.now():
        return None
    context = calendar_context(record.owner_email, record.graph_event_id, start, end)
    return next(iter(ensure_jobs([('attendance', context)]).values()))


def claim_job(kinds, *, owner=None, prefer_overdue=False, not_before=None):
    # Old archive rows are retained for history but can never be claimed again.
    kinds = tuple(kind for kind in kinds if kind in METADATA_JOB_CAPS)
    if not kinds:
        return None
    now = timezone.now()
    scope = Q(owner_email=owner) if owner else Q()
    if not_before is not None:
        boundary = _instant(not_before)
        if boundary is None:
            raise ValueError('An aware recording discovery boundary is required.')
        scope &= (Q(kind='calendar', context__end__gt=boundary.isoformat())
                  | Q(kind__in=('evidence','attendance'), context__start__gte=boundary.isoformat()))
    due = Q(next_run_at__lte=now) & (~Q(state='running') | Q(lease_until__lte=now))
    if not CoachingRecordingJob.objects.filter(due, scope, kind__in=kinds).exists():
        return None
    database = router.db_for_write(CoachingRecordingJob) or 'default'
    with transaction.atomic(using=database):
        # One short transaction lock coordinates the tenant-wide budget across
        # web workers/services and CLI runners; no lock is held during I/O.
        if connections[database].vendor == 'postgresql':
            with connections[database].cursor() as cursor:
                cursor.execute('SELECT pg_advisory_xact_lock(%s,%s)', [1346525001, 1])
        active = CoachingRecordingJob.objects.filter(state='running', lease_until__gt=now)
        counts = dict(active.values('kind').annotate(total=Count('key')).values_list('kind', 'total'))
        metadata = sum(counts.get(kind, 0) for kind in METADATA_JOB_CAPS)
        # A slow mailbox must never occupy the two recording-discovery slots.
        allowed = [kind for kind in kinds if metadata < 3 and counts.get(kind, 0) < METADATA_JOB_CAPS[kind]]
        if not allowed:
            return None
        rows = CoachingRecordingJob.objects.select_for_update(skip_locked=True).filter(due, scope, kind__in=allowed)
        priority = Case(When(kind='calendar', then=Value(0)), When(kind='attendance', then=Value(1)), default=Value(2), output_field=IntegerField())
        # Recover an interrupted lease promptly, then serve explicit navigation
        # and new occurrences before routine recent/historical refreshes. Within
        # maintenance, oldest due wins instead of continually refreshing hot rows.
        interrupted = Q(state='running', lease_until__lte=now)
        foreground = Q(state='queued') | Q(state='idle', updated_at__gt=F('last_success_at'))
        recent = Q(context__end__gte=(now-timedelta(days=2)).isoformat())
        cohort = Case(When(interrupted, then=Value(0)), When(foreground, then=Value(1)),
                      When(recent, then=Value(2)), default=Value(3), output_field=IntegerField())
        requested = Case(When(foreground, then=F('updated_at')), output_field=DateTimeField())
        ordering = [cohort, priority, requested.desc(nulls_last=True), 'next_run_at', 'key']
        if prefer_overdue:
            # One in five claims is reserved for aging retries. Giving *every*
            # old row priority could strand a new lecture behind years of scans.
            overdue = Q(next_run_at__lte=now-timedelta(hours=1))
            age = Case(When(overdue, then=Value(0)), default=Value(1), output_field=IntegerField())
            oldest_due = Case(When(overdue, then=F('next_run_at')), output_field=DateTimeField())
            ordering = [age, oldest_due, *ordering]
        row = rows.order_by(*ordering).first()
        if row is None:
            return None
        # A manual refresh, notification or recovered lease is not a routine scan.
        row._routine_scan = row.state == 'idle' and row.updated_at == row.last_success_at
        row.claim = uuid.uuid4()
        row.state = 'running'
        row.lease_until = now + timedelta(minutes=10)
        row.next_run_at = row.lease_until
        row.attempts += 1
        row.save(update_fields=['claim', 'state', 'lease_until', 'next_run_at', 'attempts', 'updated_at'])
        return row


def _archive_delay(row, previous, result, seconds, now):
    """Back off only identical successful daily reads of closed historical windows."""
    if (seconds != delivery.DAY or not getattr(row, '_routine_scan', False)
            or row.attempts != 1 or row.error_code or not delivery.enabled()):
        return seconds
    end = _instant(row.context.get('end'))
    if (not end or end > now - timedelta(days=30) or not row.last_success_at
            or not end <= row.last_success_at <= now - timedelta(days=1)):
        return seconds
    if row.kind == 'calendar':
        eligible = isinstance(result.get('events'), list) and not result.get('invalidEvents')
    elif row.kind == 'evidence':
        eligible = result.get('artifacts') == [] and (
            result.get('noTeams') is True or (result.get('base') and result.get('organizer')))
    elif row.kind == 'attendance':
        eligible = result.get('reportCount') == 0 and result.get('sourceKey')
    else:
        return seconds
    return 7 * delivery.DAY if eligible and result == previous else seconds


def complete(row, result, *, seconds=None):
    now = timezone.now()
    database = router.db_for_write(CoachingRecordingJob) or 'default'
    with transaction.atomic(using=database):
        previous = row.result
        if row.kind == 'evidence':
            current = CoachingRecordingJob.objects.using(database).select_for_update().filter(pk=row.pk, claim=row.claim).first()
            if current is None:
                return 0
            previous = current.result
            saved = {item['graph_artifact_id']: item.get('lmsBunnyRecording')
                     for item in current.result.get('artifacts', [])}
            files = []
            for artifact in result.get('artifacts', []):
                before = saved.get(artifact['graph_artifact_id']) or {}
                incoming = artifact.get('lmsBunnyRecording') or {}
                previous_time, incoming_time = _instant(before.get('updatedAt')), _instant(incoming.get('updatedAt'))
                if (before.get('importId') and before.get('importId') == incoming.get('importId')
                        and previous_time and incoming_time and previous_time > incoming_time):
                    artifact = {**artifact, 'lmsBunnyRecording': before}
                files.append(artifact)
            if 'artifacts' in result:
                result = {**result, 'artifacts': files}
        partial = row.kind == 'calendar' and result.get('invalidEvents')
        seconds = _archive_delay(row, previous, result, seconds, now)
        changed = CoachingRecordingJob.objects.using(database).filter(pk=row.pk, claim=row.claim).update(
            result=result, state='idle', claim=None, lease_until=None, last_success_at=now,
            next_run_at=now + timedelta(seconds=seconds) if seconds else None,
            attempts=0, error_code='calendar_incomplete' if partial else '', retryable=True, updated_at=now)
        if changed and row.kind == 'calendar':
            from .recordings_index import publish_calendar_index
            publish_calendar_index(row.key, row.context, result['events'], now, using=database,
                                   preserve_recordings=not partial)
            if (delivery.enabled() and delivery.calendars_enabled() and connections[database].vendor == 'postgresql'
                    and _instant(row.context['end']) >= now and result['events']):
                from .coach_watches import request_scan
                transaction.on_commit(request_scan, using=database)
            # A recovered mailbox releases older paused windows. Their saved
            # data remains usable while its own date window is refreshed.
            CoachingRecordingJob.objects.using(database).filter(kind='calendar', owner_email=row.owner_email,
                state='failed', retryable=False, error_code__in=(*ACCOUNT_FAILURES, 'access_revoked')).filter(
                    Q(last_success_at__isnull=True) | Q(last_success_at__lte=now)).update(
                        state='queued', error_code='', retryable=True, next_run_at=now, updated_at=now)
    return changed


def _history_delay(context, *, attendance=False, has_reports=False, ready=False):
    """Keep recent discovery responsive and reconcile older evidence at most every four hours."""
    end = _instant(context.get('end'))
    if delivery.enabled():
        return delivery.next_check(end, timezone.now(), settled=has_reports or ready)
    age = timezone.now() - end if end else timedelta(0)
    if age < timedelta(days=2):
        return 3600 if attendance and has_reports else 300
    if not attendance and age >= timedelta(days=7):
        return 86400
    return 4 * 3600


def execute_job(row):
    from .recordings_api import _coaches
    from .recordings_calendar import load_coach_calendar
    from .recordings_calendar_sync import fetch_recordings, fetch_attendance, CalendarMeetingWithoutTeams
    from .recordings_transport import recording_accessible
    from .views import persist_coach_meeting_snapshots
    if row.owner_email not in {coach['email'] for coach in _coaches(active_only=True)}:
        raise PermissionError('Coach access was revoked.')
    context = row.context
    if context['owner'] != row.owner_email:
        raise ValueError('Invalid job owner.')
    if row.kind == 'review-session':
        from .automatic_review_sessions import refresh_review_session
        refresh_review_session(row)
        return
    if row.kind == 'review-evidence':
        from .review_meeting_evidence import refresh_linked_evidence
        refresh_linked_evidence(row)
        return
    if row.kind == 'review-link':
        from .outlook_review_links import refresh_booking
        checked = {}
        options = {'checked': checked} if delivery.enabled() and delivery.calendars_enabled() else {}
        seconds = refresh_booking(context, **options)
        complete(row, checked, seconds=seconds)
        return
    if row.kind == 'calendar':
        start, end = _instant(context['start']), _instant(context['end'])
        received = load_coach_calendar(row.owner_email, start, end)
        events = []
        now = timezone.now()
        scheduled = delivery.enabled()
        items = []
        for event in received:
            # Outlook permits point appointments. They cannot identify a recording
            # window. Keep the other occurrences and flag the incomplete calendar.
            begin = _event_instant(event.get('start'))
            if begin and begin == _event_instant(event.get('end')) and event.get('id'):
                continue
            events.append(event)
            if event.get('isCancelled'):
                continue
            occurrence = event_context(row.owner_email, event)
            if _instant(occurrence['start']) <= now:
                items.append(('evidence', occurrence, {'event': event}))
            elif scheduled and _instant(occurrence['start']) <= now + timedelta(seconds=delivery.GRAPH_RECOVERY, minutes=30):
                # A future slot may move. Require a new occurrence check when it comes due.
                items.append(('evidence', occurrence))
        if received and not events:
            # An unreadable page is not proof the mailbox has no meetings.
            raise IncompleteCalendar('Calendar contains only zero-duration entries.')
        # Enqueue before publishing idle: a reader must never see a completed
        # calendar with no evidence jobs yet and stop polling prematurely.
        items.sort(key=lambda item: item[1]['end'])
        if scheduled:
            ensure_jobs(items, background=True, include_result=False,
                        due=lambda ctx: max(now, _instant(ctx['end']) + timedelta(minutes=1)))
        else:
            ensure_jobs(items)
        interval = delivery.GRAPH_RECOVERY if scheduled else 300
        result = {'events': events}
        if len(received) != len(events):
            result['invalidEvents'] = len(received) - len(events)
            log.warning('Skipped %d zero-duration calendar entries.', result['invalidEvents'])
        complete(row, result, seconds=interval if end >= now - timedelta(days=2) else 86400)
        return
    if row.kind == 'evidence':
        event = row.result.get('event') or {}
        try:
            base, organizer, artifacts = fetch_recordings(context, event, recover=True)
        except CalendarMeetingWithoutTeams:
            complete(row, {'event': event, 'artifacts': [], 'reports': [], 'noTeams': True}, seconds=86400)
            return
        from .recordings_bunny import retain_ready
        artifacts = retain_ready(row, artifacts)
        previous = {item['graph_artifact_id']: item for item in row.result.get('artifacts', [])}
        for artifact in artifacts:
            try:
                saved = previous.get(artifact['graph_artifact_id'], {})
                checked = _instant(saved.get('sourceCheckedAt'))
                if saved.get('sourceAvailable') and checked and checked > timezone.now() - timedelta(hours=24):
                    artifact.update(sourceAvailable=True, sourceCheckedAt=checked.isoformat())
                else:
                    artifact['sourceAvailable'] = recording_accessible(base, artifact['graph_artifact_id'])
                    artifact['sourceCheckedAt'] = timezone.now().isoformat()
            except Exception:
                artifact['sourceAvailable'] = False
        ready = bool(artifacts) and all(item.get('sourceAvailable') or
            (item.get('lmsBunnyRecording') or {}).get('state') == 'ready' for item in artifacts)
        delay = _history_delay(context, ready=ready)
        from .recordings_bunny import enqueue_evidence
        recovered_base = bool(base) and not row.result.get('base')
        row.result = {**row.result, 'base': base, 'organizer': organizer}
        row.result.pop('noTeams', None)
        artifacts = enqueue_evidence(row, artifacts)
        changed = complete(row, {**row.result, 'event': event, 'base': base, 'organizer': organizer, 'artifacts': artifacts}, seconds=delay)
        from .recordings_bunny import eligible
        automatic = eligible(context)
        if changed and automatic:
            # The worker must save attendance even when nobody opens the drawer.
            # Existing requests/leases coalesce and Microsoft I/O remains separate.
            ensure_jobs([('attendance', context)], background=True)
        # Recovery can make attendance available even without a recording.
        # Wake an existing waiter only. Never disturb a lease or manual retry.
        late_part = automatic and any(item['graph_artifact_id'] not in previous for item in artifacts)
        if changed and (recovered_base or late_part):
            now = timezone.now()
            due_later = Q(next_run_at__gt=now)
            if delivery.enabled():
                due_later |= Q(next_run_at__isnull=True)
            waiting = CoachingRecordingJob.objects.filter(
                pk=job_key('attendance', context), owner_email=row.owner_email,
                kind='attendance', state='idle', lease_until__isnull=True,
                claim__isnull=True,
            ).filter(due_later)
            if not late_part:
                waiting = waiting.filter(result={})
            if waiting.update(next_run_at=now, updated_at=now):
                graph_wakeup.notify('jobs')
        return
    if row.kind == 'attendance':
        source = CoachingRecordingJob.objects.filter(pk=job_key('evidence', context)).first()
        if not source or not source.result.get('base'):
            if source and source.state == 'failed' and not source.retryable:
                # A failed lookup cannot yield attendance until evidence recovers.
                # Serialise with the evidence commit so its wake cannot be lost.
                database = router.db_for_write(CoachingRecordingJob) or 'default'
                with transaction.atomic(using=database):
                    current = CoachingRecordingJob.objects.using(database).select_for_update().filter(
                        pk=source.pk, owner_email=row.owner_email, kind='evidence').first()
                    if current and current.state == 'failed' and not current.retryable and not current.result.get('base'):
                        # The evidence commit wakes an empty waiter when a source becomes available.
                        # A parked source cannot produce attendance by polling it every four hours.
                        wait = delivery.DAY if current.result.get('noTeams') else delivery.GRAPH_RECOVERY
                        if delivery.enabled() and current.next_run_at is None:
                            wait = None
                        complete(row, {}, seconds=wait)
                        return
            ensure_jobs([('evidence', context)])
            wait = _history_delay(context) if delivery.enabled() else 30
            complete(row, {}, seconds=86400 if source and source.result.get('noTeams') else wait)
            return
        organizer = source.result.get('organizer') or (((source.result.get('event') or {}).get('organizer') or {}).get('emailAddress') or {}).get('address') or row.owner_email
        artifacts = source.result.get('artifacts', [])
        reports = fetch_attendance(context, source.result['base'])
        record = calendar_record(context, organizer=organizer)
        tracker = [{**person, 'id': person['email'] or f'actual:{index}', 'attended': person['status'] == 'attended'}
                   for index, person in enumerate(attendance_rows(reports))]
        stored = persist_coach_meeting_snapshots(record, artifacts=artifacts, attendance_reports=reports, attendance_tracker={'tracker': tracker})
        if not stored.get('stored'):
            raise RuntimeError('Evidence metadata could not be saved.')
        delay = _history_delay(context, attendance=True, has_reports=bool(reports))
        result = {'reportCount': len(reports)}
        if not reports and delay == delivery.DAY and delivery.enabled():
            # Two empty reports are comparable only for the same verified meeting.
            result['sourceKey'] = sha256(source.result['base'].encode()).hexdigest()
        complete(row, result, seconds=delay)
        return
    raise ValueError('Unknown recording job kind.')


def _failure_delay(row, failure, error, now):
    # A missing legacy ID cannot release a slot. Explicit retries clear error_code.
    if (row.kind == 'review-link' and isinstance(error, MissingReviewOccurrence)
            and row.error_code == 'review-link_unavailable' and row.attempts >= 3 and delivery.enabled()):
        return max(delivery.link_delay(error.start, now), provider_delay(error))
    if failure['retryable']:
        # Only repeated generic errors on old windows get the recovery cadence.
        # Keep fresh requests, changed errors and provider-specific retries independent.
        if (row.kind in ('calendar', 'evidence') and row.attempts >= 4
                and row.error_code == failure['code'] and delivery.enabled()
                and row.error_code in ('calendar_read_failed', 'evidence_unavailable')):
            end = _instant(row.context.get('end'))
            if end and end <= now - timedelta(days=30):
                return max(delivery.GRAPH_RECOVERY, provider_delay(error))
        minimum = 300 if row.kind in ('review-session', 'review-evidence') else 30
        return retry_delay(row.attempts + 1, identity=row.key, minimum=minimum, failure=error)

    code = failure['code']
    delay = delivery.GRAPH_RECOVERY if code == 'calendar_incomplete' else delivery.DAY
    if row.kind in ('evidence', 'attendance') and code in ('evidence_access_denied', 'calendar_access_denied'):
        # Recheck a recovered grant without changing any authorization rule.
        delay = min(3600, 300 * 2 ** min(max(row.attempts - 1, 0), 4))
        if delivery.enabled() and row.attempts >= 3:
            delay = max(delay, delivery.SWEEP)
    elif (row.kind == 'evidence' and row.attempts >= 3 and row.error_code == code
          and code in HISTORICAL_FAILURES):
        # A new error, a manually refreshed job and a recent occurrence still
        # get the normal check, independently of notification rollout.
        end = _instant(row.context.get('end'))
        if (delivery.enabled() and row.attempts >= 4 and end and end <= now - timedelta(days=30)
                and not provider_delay(error)):
            # Leave the failure and saved evidence visible for a scoped retry.
            # An actual reschedule produces a distinct occurrence key.
            return None
        if end and end <= now - timedelta(days=7):
            delay = 7 * delivery.DAY
    return max(delay, provider_delay(error))


def run_one(kinds=('calendar', 'evidence', 'attendance', 'review-link', 'review-evidence'), *, owner=None, prefer_overdue=False, not_before=None):
    options = {'owner': owner}
    if prefer_overdue:
        options['prefer_overdue'] = True
    if not_before is not None:
        options['not_before'] = not_before
    row = claim_job(kinds, **options)
    if row is None:
        return None
    status = 'complete'
    try:
        with delivery.job_scope(row.kind, row.key, row.attempts):
            execute_job(row)
    except Exception as error:
        status = 'failed'
        failure = (evidence_failure(error) if row.kind == 'evidence'
                   else {'code': 'access_revoked', 'retryable': False} if isinstance(error, PermissionError)
                   else calendar_failure(error))
        code = failure['code'] if row.kind in ('calendar', 'evidence') else 'access_revoked' if isinstance(error, PermissionError) else f'{row.kind}_unavailable'
        now = timezone.now()
        delay = _failure_delay(row, failure, error, now)
        with delivery.job_scope(row.kind, row.key, row.attempts):
            delivery.record_retry(delay, failure['retryable'])
        deadline = now + timedelta(seconds=delay) if delay is not None else None
        database = router.db_for_write(CoachingRecordingJob) or 'default'
        with transaction.atomic(using=database):
            changed = CoachingRecordingJob.objects.filter(pk=row.pk, claim=row.claim).update(
                state='failed', claim=None, lease_until=None, next_run_at=deadline,
                error_code=code, retryable=failure['retryable'], updated_at=now)
            if changed and row.kind == 'calendar' and code == 'access_revoked':
                # One check covers only previously revoked windows. New jobs,
                # explicit retries, other owners and live leases stay untouched.
                CoachingRecordingJob.objects.using(database).filter(
                    kind='calendar', owner_email=row.owner_email, state='failed',
                    error_code=code, retryable=False, next_run_at__lt=deadline,
                ).update(next_run_at=deadline)
            if changed and row.kind == 'calendar' and code in ACCOUNT_FAILURES and not failure['retryable']:
                # Pause already queued windows too, without changing another
                # worker's lease or replacing any source/evidence history.
                CoachingRecordingJob.objects.filter(kind='calendar', owner_email=row.owner_email
                    ).exclude(pk=row.pk).exclude(state='running').filter(
                        Q(last_success_at__isnull=True) | Q(last_success_at__lte=now)).update(
                            state='failed', error_code=code, retryable=False, next_run_at=deadline, updated_at=now)
        log.warning('Coaching recording %s job failed (%s); evidence retained.', row.kind, code)
    finally:
        close_old_connections()
    return status


def _loop(kinds, signal=None):
    processed = 0
    idle = 5
    check_deadline = True
    while not _stop.is_set():
        listening = signal is not None and _listening.is_set()
        try:
            if listening and check_deadline:
                seconds = _claim_wait(kinds)
                if seconds:
                    close_old_connections()
                    from .worker_capacity import coach
                    if coach.wait(signal, graph_wakeup.idle_wait(seconds)):
                        return
                    signal.clear()
                    continue
            worked = run_one(kinds, prefer_overdue=True) if processed % 5 == 4 else run_one(kinds)
            if worked:
                processed += 1
                idle = 5
                check_deadline = False
        except Exception as error:
            log.warning('Coaching recording worker unavailable (%s).', type(error).__name__)
            worked = False
            close_old_connections()
            if listening:
                check_deadline = True
                signal.wait(30)
                signal.clear()
                continue
        if not worked:
            if listening:
                # Due rows can be temporarily ineligible while another thread holds capacity.
                close_old_connections()
                if check_deadline:
                    signal.wait(5)
                    signal.clear()
                check_deadline = True
                continue
            notified = _wake.wait(idle)
            _wake.clear()
            idle = min(30, idle * 2) if delivery.enabled() and not notified else 5


def start_workers(*, listener=None):
    """Start only for an explicit coaching request, never on import or in tests."""
    global _listening
    if (getattr(settings, 'COACH_TEST_MODE', False) or any(arg in ('test', 'pytest') for arg in sys.argv)
            # Single-pass CLI workers drain the queue synchronously. Daemon
            # threads would be killed at command exit, leaving ten-minute
            # leases behind and repeatedly delaying otherwise healthy work.
            or any(arg in ('process_session_results', 'process_coaching_recordings', 'run_session_jobs') for arg in sys.argv)
            or 'PYTEST_CURRENT_TEST' in os.environ
            or os.environ.get('COACH_RECORDINGS_AUTOMATIC', 'true').lower() in ('false', '0', 'off')):
        return False
    with _lock:
        if any(thread.is_alive() for thread in _threads):
            return True
        if graph_wakeup.enabled():
            # Web-hosted queues need the same signals as the dedicated coordinator.
            listener = listener or graph_wakeup.Listener(jobs=wake_claims)
            _listening = listener.connected
            listener.start()
        for index, kinds in enumerate([('calendar', 'review-link'), ('evidence',), ('evidence',), ('attendance', 'review-session', 'review-evidence')]):
            signal = threading.Event()
            _signals.append(signal)
            thread = threading.Thread(target=_loop, args=(kinds, signal), daemon=True, name=f'coach-recordings-{index}')
            thread.start()
            _threads.append(thread)
    return True
