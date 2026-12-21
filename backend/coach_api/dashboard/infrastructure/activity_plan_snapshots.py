"""Persisted, per-learner plan counts. HTTP reads never build a learning plan.

Uses the existing projection store, independently of the whole-dashboard outbox.
Committed, learner-scoped events request finite builds; reads never start workers.
Dirty rows retain their last value, and a lease protects concurrent changes.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import logging
import os
import threading
import uuid

from django.conf import settings
from django.db import connections, transaction
from django.db.models import Q
from django.db.models.functions import Lower, Trim
from django.utils import timezone

from learner_api.models import LearnerProfile, EnrolmentUser
from read_models.models import ReadModel

log = logging.getLogger("coach_api.activity_plan_snapshots")
MODEL = 'coach.activity-plan'
SCOPE = 'learner-profile'
VERSION = 2
ALIAS = 'enrolment'
LEASE = timedelta(minutes=5)
RECHECK = timedelta(hours=24)
_lock = threading.Lock()
_builders = ThreadPoolExecutor(max_workers=2, thread_name_prefix='activity-snapshot')
_requests = {}


def store():
    return ReadModel.objects.using(ALIAS).filter(model_key=MODEL, scope_type=SCOPE)


def ensure_profiles(ids):
    """Prepare selected summaries; never replace a successful projection or start work."""
    now = timezone.now()
    ReadModel.objects.using(ALIAS).bulk_create([
        ReadModel(model_key=MODEL, scope_type=SCOPE, scope_id=str(pk), schema_version=VERSION,
                  payload={}, expires_at=now) for pk in set(ids)
    ], ignore_conflicts=True)


def mark_dirty(ids, *, using=ALIAS):
    """Called in/on commit of source writes. No calculated values are discarded."""
    ids = tuple(sorted(set(ids)))
    if not ids:
        return
    def invalidate():
        try:
            selected = store().filter(scope_id__in=[str(pk) for pk in ids])
            # New source data supersedes a failed build's backoff. Keep an
            # active builder's token/lease so concurrent builds still serialize.
            selected.filter(source_revision__error=True).update(source_revision={})
            selected.update(expires_at=timezone.now())
            request_refresh(ids)
        except Exception:
            log.warning('activity_plan_invalidation_failed', exc_info=True)
    transaction.on_commit(invalidate, using=using)


def mark_sources_dirty(source_ids, *, using=ALIAS):
    source_ids = tuple(set(source_ids))
    if source_ids:
        def invalidate():
            try:
                ids = list(LearnerProfile.objects.using(using).filter(enrolment_id__in=source_ids).values_list('pk', flat=True))
                mark_dirty(ids, using=using)
            except Exception:
                log.warning('activity_plan_source_invalidation_failed', exc_info=True)
        transaction.on_commit(invalidate, using=using)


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
        now = timezone.now()
        for item in items:
            pk = int(item['id'])
            fields = snapshot_fields(rows.get(pk), owned.get(pk), now=now) if pk in owned else {
                'activityPlan': None, 'activityPlanState': 'unavailable', 'activityPlanCalculatedAt': None}
            item.update(fields)
    except Exception:
        log.warning('activity_plan_snapshot_read_failed', exc_info=True)
        for item in items:
            item.update(activityPlan=None, activityPlanState='unavailable', activityPlanCalculatedAt=None)


def _claim(scope_ids):
    if not scope_ids:
        return None
    now = timezone.now()
    with transaction.atomic(using=ALIAS):
        # Serialize the short lease claim across web processes.
        with connections[ALIAS].cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [673140921])
        # The finite executor bounds work. A global "four busy rows" check
        # used to drop unrelated requested IDs without scheduling their work.
        due = store().filter(expires_at__lte=now, scope_id__in=list(map(str, scope_ids)))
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
    from coach_api.dashboard.application.activity_plan_counts import plan_activity_counts
    from coach_api.activity_plan_reconcile import fingerprints
    from learner_api.learning_plan import install_canonical_training_plan_modules
    revision = fingerprints([profile_id]).get(profile_id)
    profile = LearnerProfile.objects.using(ALIAS).get(pk=profile_id)
    source = EnrolmentUser.all_learners.using(ALIAS).get(pk=profile.enrolment_id)
    canonical_plan = install_canonical_training_plan_modules(source, profile)
    plan = plan_activity_counts(source, profile, as_of=as_of, include_record_counts=True)
    records = plan.pop('completedRecords')
    if not revision or fingerprints([profile_id]).get(profile_id) != revision:
        raise ValueError('Source changed while calculating activity counts')
    return {'enrolmentId': source.pk, 'activityPlan': plan, 'completedRecords': records,
            'activityModuleIds': [entry['moduleId'] for entry in canonical_plan if entry.get('moduleId')],
            'activityInheritedGroupId': None,
            'calculatedAt': as_of.isoformat(), 'sourceFingerprint': revision}


def refresh_one(scope_ids):
    row = None
    try:
        row = _claim(scope_ids)
        if row is None:
            return False
        started = timezone.now()
        payload = build_payload(int(row.scope_id), as_of=started)
        # A save/mark/delete arriving during the build changes expires_at. Keep
        # that dirty marker; never publish a falsely fresh result.
        saved = store().filter(pk=row.pk, source_revision=row.source_revision, expires_at=row.expires_at).update(
            payload=payload, schema_version=VERSION, refreshed_at=started,
            expires_at=started + RECHECK, source_revision={}, status=ReadModel.STATUS_READY)
        if not saved:
            store().filter(pk=row.pk, source_revision=row.source_revision).update(source_revision={})
        return bool(saved)
    except Exception as error:
        failures = 1
        if row is not None and isinstance(row.source_revision, dict):
            failures = int(row.source_revision.get('failures') or 0) + 1
        log.warning('activity_plan_snapshot_refresh_failed %s', failure_summary(error, failures))
        if row is not None:
            failed = store().filter(pk=row.pk, source_revision=row.source_revision,
                expires_at=row.expires_at).update(source_revision={'error': True, 'failures': failures,
                    'leaseUntil': (timezone.now() + retry_after(failures)).isoformat()})
            if not failed:
                # A committed source change superseded this build. Releasing
                # the dirty lease publishes that pending change to any viewer,
                # including one connected to another web process.
                store().filter(pk=row.pk, source_revision=row.source_revision).update(source_revision={})
        return False
    finally:
        connections.close_all()


def failure_summary(error, failures):
    """Keep retry diagnostics without logging private exception messages."""
    kind = f'{type(error).__module__}.{type(error).__name__}'
    return (f'error={kind} status={getattr(error, "status", "")} code={getattr(error, "code", "") or ""} '
            f'failures={failures}')


def retry_after(failures):
    """1, 2, 4 ... minutes after each failure in a row, at most 1 hour, so a
    learner whose snapshot keeps failing isn't rebuilt every minute."""
    return timedelta(minutes=min(60, 2 ** max(0, failures - 1)))


RECONCILE_CLAIM_KEY = 'coach:activity-plan-reconcile'


def reconcile_interval():
    return max(int(getattr(settings, 'COACH_ACTIVITY_PLAN_RECONCILE_SECONDS', 60)), 5)


def claim_reconcile(interval):
    """True for exactly one process per interval across all coach tasks.

    Retained for explicit reconciliation callers; event-driven refreshes do
    not start a polling worker. The shared cache lets one caller claim each
    interval. Cache failure permits reconciliation rather than blocking it.
    """
    try:
        from django.core.cache import cache
        return bool(cache.add(RECONCILE_CLAIM_KEY, os.getpid(), timeout=interval))
    except Exception:
        log.warning('activity_plan_reconcile_claim_failed', exc_info=True)
        return True


def request_refresh(ids):
    """One task per affected learner; only a new write can request another pass."""
    with _lock:
        for pk in set(ids):
            queued = pk in _requests
            _requests[pk] = uuid.uuid4().hex
            if not queued:
                try:
                    _builders.submit(_refresh_requested, pk)
                except Exception:
                    _requests.pop(pk, None)
                    raise


def _refresh_requested(pk):
    with _lock:
        revision = _requests[pk]
    try:
        # Deletion events must not recreate a projection for a missing profile.
        exists = LearnerProfile.objects.using(ALIAS).filter(pk=pk, enrolment_id__isnull=False).exists()
        if exists:
            ensure_profiles([pk])
            refresh_one([pk])
    except Exception:
        log.warning('activity_plan_requested_refresh_failed', exc_info=True)
    finally:
        connections.close_all()
        with _lock:
            if _requests.get(pk) != revision:
                # This is another committed write, never a timer/failure retry.
                try:
                    _builders.submit(_refresh_requested, pk)
                except Exception:
                    _requests.pop(pk, None)
                    log.warning('activity_plan_requested_refresh_enqueue_failed', exc_info=True)
            else:
                _requests.pop(pk, None)
