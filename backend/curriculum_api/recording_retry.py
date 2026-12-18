"""Retry the same recording import independently of meeting discovery.

The existing worker drains this queue. Retry state lives with the import so a
process restart retains both its delay and its original Microsoft/Bunny identity.
No maximum attempt count can strand an otherwise recoverable recording.
"""
from datetime import timedelta, timezone as datetime_timezone
import hashlib
import logging
import os
import re
import socket

from django.db import connections
from django.db.models import CharField, Exists, OuterRef, Q, Value
from django.db.models.functions import Cast, Replace
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import CurriculumVideoImport
from .recording_backoff import provider_delay, retry_delay

KINDS = ('coach_recording', 'live_session')
STATES = ('queued', 'processing', 'uploading', 'failed')
logger = logging.getLogger(__name__)


def clock():
    return timezone.now()


def _stamp(value):
    return value.astimezone(datetime_timezone.utc).isoformat(timespec='microseconds')


def due(asset, now=None):
    """Recheck under the import lock; another entry point must respect backoff."""
    state = asset.scope.get('recording_retry') or {}
    try:
        next_at = parse_datetime(state.get('next_at') or '')
    except (TypeError, ValueError, AttributeError):
        next_at = None
    if next_at and timezone.is_aware(next_at) and next_at > (now or clock()):
        return False
    # Archive discovery can call process() without passing through run_pending.
    # Recheck the same journal under the parent lock before claiming a lease.
    if asset.target_kind == 'live_session' and asset.scope.get('tutor_video_binding'):
        return without_held_transfers(CurriculumVideoImport.objects.filter(pk=asset.pk)).exists()
    return True


def failure_details(failure, stage):
    """Controlled diagnostics only: never exception messages, locals or URLs."""
    from .bunny_stream import MissingBunnyCredential

    detail = {'at': _stamp(clock()), 'stage': stage if stage in ('transfer', 'publication', 'processing') else 'transfer',
              'runtime': 'ecs' if os.environ.get('ECS_CONTAINER_METADATA_URI_V4') else 'standalone',
              'dispatcher': os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() == 'true',
              'instance': hashlib.sha256(socket.gethostname().encode()).hexdigest()[:12]}
    name = type(failure).__name__
    detail['type'] = name if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,63}', name) else 'Exception'
    detail['kind'] = 'missing_bunny_credential' if isinstance(failure, MissingBunnyCredential) else 'exception'
    status = getattr(failure, 'status_code', None) or getattr(failure, 'status', None)
    if type(status) is int and 100 <= status <= 599:
        detail['http_status'] = status
    wait = provider_delay(failure)
    if wait:
        detail['provider_delay_seconds'] = wait
    frames, current = [], getattr(failure, '__traceback__', None)
    while current is not None:
        module = str(current.tb_frame.f_globals.get('__name__', ''))
        function = current.tb_frame.f_code.co_name
        if (module.startswith(('curriculum_api.', 'coach_api.'))
                and re.fullmatch(r'[A-Za-z0-9_.]{1,160}', module)
                and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,80}', function)):
            frames.append(f'{module}:{function}:{current.tb_lineno}')
        current = current.tb_next
    detail['locations'] = frames[-5:]
    return detail


def schedule(asset, *, failure=None, stage='transfer'):
    """Persist only retry metadata, leaving source, destination and GUID intact."""
    scope = dict(asset.scope)
    previous = scope.get('recording_retry') or {}
    if asset.status in ('ready', 'superseded'):
        scope.pop('recording_retry', None)
        scope.pop('recording_failure', None)
    else:
        try:
            failures = max(0, int(previous.get('failures', 0)))
        except (TypeError, ValueError, AttributeError):
            failures = 0
        if asset.status == 'failed':
            failures += 1
            delay = retry_delay(failures, identity=str(asset.pk), failure=failure)
            if failure is not None:
                detail = failure_details(failure, stage)
                scope['recording_failure'] = detail
                logger.warning('Recording import %s retry kind=%s stage=%s runtime=%s dispatcher=%s instance=%s locations=%s.',
                    asset.pk, detail['kind'], detail['stage'], detail['runtime'], detail['dispatcher'],
                    detail['instance'], ','.join(detail['locations']))
        else:
            # Encoding is polled, not uploaded again. Transient failure backoff
            # remains bounded at one hour, even after many worker restarts.
            delay = 60
        scope['recording_retry'] = {
            'failures': failures,
            'next_at': _stamp(clock() + timedelta(seconds=delay)),
        }
    asset.scope = scope


def without_held_transfers(rows):
    """A transfer poll cannot approve a held edit. Keep the slot for a runnable job.

    resume_repaired_jobs changes the child to waiting before waking the parent.
    A reviewed pre-lecture opening still needs the ordinary exclusion publisher.
    This is only a scheduling filter, never a media approval.
    """
    from .tutor_video_evidence import PART_KIND
    from .tutor_video_jobs import JOB_KIND, JOURNAL_STATUS, POST_ENCODE_REVIEWS
    from .tutor_video_policy import VERSION

    # Journal references use dashed UUID strings. SQLite stores UUIDs as hex.
    parent = Cast(OuterRef('pk'), CharField())
    related = CurriculumVideoImport.objects.filter(
        status=JOURNAL_STATUS, component_id=OuterRef('component_id'),
        scope__binding=OuterRef('scope__tutor_video_binding'))
    if connections[rows.db].features.has_native_uuid_field:
        related = related.filter(target_id=parent)
    else:
        related = related.alias(parent_hex=Replace('target_id', Value('-'))).filter(parent_hex=parent)
    held = related.filter(target_kind=JOB_KIND, scope__state='review_required',
                          scope__reason__in=POST_ENCODE_REVIEWS)
    opening = related.filter(target_kind=PART_KIND, scope__revoked_at__isnull=True)
    # The encoder finishes independently. A processing parent still has to
    # publish the delay to the learner, as does an interrupted publication.
    # Only suppress settled holds. Lease expiry and backoff are checked by
    # the caller, and dispatch never relaunches a terminal review.
    return rows.exclude(Exists(held), ~Exists(opening), target_kind='live_session',
                        scope__tutor_video_version=VERSION, status__in=('failed', 'queued'),
                        lease_until__isnull=True, scope__tutor_publication_pending__isnull=True)


def run_pending(limit=10, *, kinds=KINDS, series_ids=()):
    from .video_imports import process

    kinds = tuple(kind for kind in kinds if kind in KINDS)
    if not kinds:
        return 0
    now = clock()
    rows = CurriculumVideoImport.objects.filter(target_kind__in=kinds, status__in=STATES).filter(
        Q(lease_until__isnull=True) | Q(lease_until__lte=now),
    ).filter(Q(scope__recording_retry__next_at__isnull=True)
             | Q(scope__recording_retry__next_at__lte=_stamp(now)))
    if series_ids:
        rows = rows.filter(target_kind='live_session', target_id__in=series_ids)
    if 'live_session' in kinds:
        rows = without_held_transfers(rows)
    ids = list(rows.order_by('updated_at', 'id').values_list('pk', flat=True)[:max(1, min(limit, 100))])
    for import_id in ids:
        try:
            process(import_id)
        except Exception as failure:
            # Database outages leave the durable record/lease for the next run.
            # Never log upstream exception text, signed URLs or bearer tokens.
            logger.warning('Recording import %s needs retry (%s).', import_id, type(failure).__name__)
    return len(ids)
