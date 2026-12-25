"""Persisted, per-learner plan counts. HTTP reads never build a learning plan.

Uses the existing projection store, independently of the whole-dashboard outbox.
Dirty rows retain their last successful value. A compare-and-set lease prevents
duplicate builders and stops a concurrent source change being overwritten.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import logging
import os
import re
import threading
import time
import uuid

from django.conf import settings
from django.db import connections, transaction
from django.db.models import DateTimeField, Min, Q
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Greatest, Lower, Trim
from django.utils import timezone

from learner_api.models import LearnerProfile, EnrolmentUser
from read_models.models import ReadModel
from . import graph_delivery, graph_wakeup

log = logging.getLogger(__name__)
MODEL = 'coach.activity-plan'
SCOPE = 'learner-profile'
VERSION = 1
ALIAS = 'enrolment'
LEASE = timedelta(minutes=5)
RECHECK = timedelta(hours=24)
_thread = None
_lock = threading.Lock()
_wake = threading.Event()


def store():
    return ReadModel.objects.using(ALIAS).filter(model_key=MODEL, scope_type=SCOPE)


def _signal():
    _wake.set()
    graph_wakeup.notify('activity', using=ALIAS)


def _next_snapshot():
    # A failed build still owns its retry deadline. An early invalidation
    # must not repeatedly claim a row while another builder owns the lease.
    return store().filter(expires_at__isnull=False).aggregate(first=Min(Greatest(
        'expires_at', Cast(KeyTextTransform('leaseUntil', 'source_revision'), DateTimeField())
    )))['first']


def _idle_seconds(now, until_reconcile):
    due = _next_snapshot()
    delay = (due-now).total_seconds() if due else graph_wakeup.RECOVERY_SECONDS
    return max(1, min(max(5, delay), until_reconcile, graph_wakeup.RECOVERY_SECONDS))


def ensure_profiles(ids):
    """Queue initial summaries; never replace an existing successful projection."""
    now = timezone.now()
    ReadModel.objects.using(ALIAS).bulk_create([
        ReadModel(model_key=MODEL, scope_type=SCOPE, scope_id=str(pk), schema_version=VERSION,
                  payload={}, expires_at=now) for pk in set(ids)
    ], ignore_conflicts=True)
    transaction.on_commit(_signal, using=ALIAS)


def mark_dirty(ids=None, *, using=ALIAS):
    """Called in/on commit of source writes. No calculated values are discarded."""
    def invalidate():
        try:
            rows = store()
            if ids is not None:
                rows = rows.filter(scope_id__in=[str(pk) for pk in ids])
            if rows.update(expires_at=timezone.now()):
                _signal()
        except Exception:
            log.warning('activity_plan_invalidation_failed', exc_info=True)
    transaction.on_commit(invalidate, using=using)


def mark_sources_dirty(source_ids, *, using=ALIAS):
    ids = list(LearnerProfile.objects.using(using).filter(enrolment_id__in=source_ids).values_list('pk', flat=True))
    mark_dirty(ids, using=using)


def snapshot_fields(row, enrolment_id, *, now):
    payload = row.payload if row and row.schema_version == VERSION else {}
    plan = payload.get('activityPlan')
    if payload.get('enrolmentId') != enrolment_id:
        plan = None
    dirty = not row or row.expires_at is None or row.expires_at <= now
    state = ('updating' if dirty else 'ready') if plan else 'pending'
    if row and (row.source_revision or {}).get('error'):
        state = 'unavailable'
    result = {'activityPlan': plan, 'activityPlanState': state,
              'activityPlanCalculatedAt': payload.get('calculatedAt') if plan else None}
    if plan and type(payload.get('completedRecords')) is int:
        result['completedRecords'] = payload['completedRecords']
    return result


def attach_snapshots(owner_email, payload):
    """One bulk ownership read and one projection read, regardless of row count."""
    items = payload.get('learners') or []
    if not items:
        return
    ids = [int(item['id']) for item in items if str(item.get('id', '')).isdigit()]
    owned = dict(LearnerProfile.objects.using(ALIAS).annotate(owner=Lower(Trim('coach_email')))
        .filter(pk__in=ids, owner=owner_email.strip().lower(), enrolment_id__isnull=False).values_list('pk', 'enrolment_id'))
    try:
        rows = {int(row.scope_id): row for row in store().filter(scope_id__in=list(map(str, owned)))}
        missing = set(owned) - set(rows)
        queue_failed = set()
        if missing:
            try:
                ensure_profiles(missing)
            except Exception:
                queue_failed = missing
                log.warning('activity_plan_initial_queue_failed', exc_info=True)
        now = timezone.now()
        for item in items:
            pk = int(item['id'])
            fields = snapshot_fields(rows.get(pk), owned.get(pk), now=now) if pk in owned else {
                'activityPlan': None, 'activityPlanState': 'unavailable', 'activityPlanCalculatedAt': None}
            if pk in queue_failed:
                fields['activityPlanState'] = 'unavailable'
            item.update(fields)
        start_worker()
    except Exception:
        log.warning('activity_plan_snapshot_read_failed', exc_info=True)
        for item in items:
            item.update(activityPlan=None, activityPlanState='unavailable', activityPlanCalculatedAt=None)


def _claim(scope_ids=None):
    now = timezone.now()
    with transaction.atomic(using=ALIAS):
        # All web processes share this bound, including development runservers.
        with connections[ALIAS].cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [673140921])
        if store().filter(source_revision__has_key='token', source_revision__leaseUntil__gt=now.isoformat()).count() >= 4:
            return None
        due = store().filter(expires_at__lte=now)
        if scope_ids is not None:
            due = due.filter(scope_id__in=scope_ids)
        row = due.filter(
            Q(source_revision__leaseUntil__isnull=True) | Q(source_revision__leaseUntil__lte=now.isoformat())
        ).order_by('expires_at', 'pk').first()
        if row is None:
            return None
        claim = {'token': str(uuid.uuid4()), 'leaseUntil': (now + LEASE).isoformat()}
        previous = row.source_revision if isinstance(row.source_revision, dict) else {}
        if previous.get('failures'):
            claim['failures'] = int(previous['failures'])  # keeps the retry backoff growing
        store().filter(pk=row.pk).update(source_revision=claim)
        row.source_revision = claim
        return row


def build_payload(profile_id, *, as_of):
    from .dashboard_activity_plan import plan_activity_counts
    from .activity_plan_reconcile import fingerprints
    revision = fingerprints([profile_id]).get(profile_id)
    profile = LearnerProfile.objects.using(ALIAS).get(pk=profile_id)
    source = EnrolmentUser.all_learners.using(ALIAS).get(pk=profile.enrolment_id)
    plan = plan_activity_counts(source, profile, as_of=as_of, include_record_counts=True)
    records = plan.pop('completedRecords')
    if not revision or fingerprints([profile_id]).get(profile_id) != revision:
        raise ValueError('Source changed while calculating activity counts')
    return {'enrolmentId': source.pk, 'activityPlan': plan, 'completedRecords': records,
            'calculatedAt': as_of.isoformat(), 'sourceFingerprint': revision}


def refresh_one(scope_ids=None):
    row = None
    try:
        row = _claim() if scope_ids is None else _claim(scope_ids)
        if row is None:
            return False
        started = timezone.now()
        payload = build_payload(int(row.scope_id), as_of=started)
        # A save/mark/delete arriving during the build changes expires_at. Keep
        # that dirty marker and run again; never publish a falsely fresh result.
        saved = store().filter(pk=row.pk, source_revision=row.source_revision, expires_at=row.expires_at).update(
            payload=payload, schema_version=VERSION, refreshed_at=started,
            expires_at=started + RECHECK, source_revision={}, status=ReadModel.STATUS_READY)
        if not saved:
            store().filter(pk=row.pk, source_revision=row.source_revision).update(source_revision={})
        return True
    except Exception as error:
        failures = 1
        if row is not None and isinstance(row.source_revision, dict):
            failures = int(row.source_revision.get('failures') or 0) + 1
        log.warning('activity_plan_snapshot_refresh_failed %s', failure_summary(error, failures))
        if row is not None:
            store().filter(pk=row.pk, source_revision=row.source_revision).update(source_revision={
                'error': True, 'failures': failures,
                'leaseUntil': (timezone.now() + retry_after(failures)).isoformat()})
        return False
    finally:
        connections.close_all()


_EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')


def failure_summary(error, failures):
    """One safe log line: the error class, its status/code if it has them,
    and a short message with any e-mail address masked."""
    kind = f'{type(error).__module__}.{type(error).__name__}'
    message = _EMAIL.sub('<email>', str(getattr(error, 'message', '') or error))[:160]
    return (f'error={kind} status={getattr(error, "status", "")} code={getattr(error, "code", "") or ""} '
            f'failures={failures} detail="{message}"')


def retry_after(failures):
    """1, 2, 4 ... minutes after each failure in a row, at most 1 hour, so a
    learner whose snapshot keeps failing isn't rebuilt every minute."""
    return timedelta(minutes=min(60, 2 ** max(0, failures - 1)))


RECONCILE_CLAIM_KEY = 'coach:activity-plan-reconcile'


def reconcile_interval():
    return max(int(getattr(settings, 'COACH_ACTIVITY_PLAN_RECONCILE_SECONDS', 60)), 5)


def claim_reconcile(interval):
    """True for exactly one process per interval across all coach tasks.

    Every web process runs this worker, and reconcile() fingerprints every
    fresh snapshot in one heavy query. The shared cache (Valkey) lets a single
    process claim each interval; if the cache is unreachable the resilient
    backend falls back to a per-process cache, so each process reconciles on
    its own as before rather than never.
    """
    try:
        from django.core.cache import cache
        return bool(cache.add(RECONCILE_CLAIM_KEY, os.getpid(), timeout=interval))
    except Exception:
        log.warning('activity_plan_reconcile_claim_failed', exc_info=True)
        return True


def _reconcile_due():
    """The full interval starts after success. A crash only holds the short lease."""
    from .activity_plan_reconcile import reconcile
    from engagement_api import worker_clock
    if not graph_wakeup.enabled():
        interval = reconcile_interval()
        if claim_reconcile(interval):
            reconcile()
        return interval
    page = worker_clock.claim('activity')
    if not page:
        return worker_clock.delay('activity')
    try:
        reconcile()
    except Exception:
        page.finish(120)
        raise
    if not page.finish(graph_delivery.SWEEP):
        return worker_clock.delay('activity')
    return graph_delivery.SWEEP


def _snapshot_pass(pool, next_reconcile, connected):
    if connected:
        # Avoid taking the cross-replica transaction lock twice for an empty queue.
        due = _next_snapshot()
        now = timezone.now()
        if due is None or due > now:
            delay = (due-now).total_seconds() if due else graph_wakeup.RECOVERY_SECONDS
            return graph_wakeup.idle_wait(max(1, min(delay, graph_wakeup.RECOVERY_SECONDS,
                                                      next_reconcile-time.monotonic())))
    jobs = [pool.submit(refresh_one) for _ in range(2)]
    worked = [job.result() for job in jobs]
    if any(worked):
        return 0
    if not graph_wakeup.enabled():
        return 5
    delay = _idle_seconds(timezone.now(), next_reconcile-time.monotonic())
    return graph_wakeup.idle_wait(delay) if connected else min(delay, 60)


def _run():
    listener = graph_wakeup.Listener(activity=_wake.set).start()
    next_reconcile = 0
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix='activity-snapshot') as pool:
        while True:
            _wake.clear()
            delay = 5
            try:
                connected = listener.connected.is_set()
                if time.monotonic() >= next_reconcile:
                    try:
                        interval = _reconcile_due()
                    except Exception as exc:
                        interval = 120 if graph_wakeup.enabled() else reconcile_interval()
                        log.warning('Activity reconciliation needs retry (%s).', type(exc).__name__)
                    finally:
                        connections.close_all()
                    next_reconcile = time.monotonic() + interval
                delay = _snapshot_pass(pool, next_reconcile, connected)
            except Exception:
                log.warning('activity_plan_worker_failed', exc_info=True)
            finally:
                connections.close_all()
            from .worker_capacity import coach
            if coach.wait(_wake, delay):
                return


def start_worker():
    global _thread
    if not getattr(settings, 'COACH_ACTIVITY_PLAN_WORKER_ENABLED', True):
        return
    with _lock:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_run, name='activity-plan-snapshots', daemon=True)
            _thread.start()
