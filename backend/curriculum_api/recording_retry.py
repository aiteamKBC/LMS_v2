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

from django.db.models import Q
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
    return not next_at or timezone.is_naive(next_at) or next_at <= (now or clock())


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
    ids = list(rows.order_by('updated_at', 'id').values_list('pk', flat=True)[:max(1, min(limit, 100))])
    for import_id in ids:
        try:
            process(import_id)
        except Exception as failure:
            # Database outages leave the durable record/lease for the next run.
            # Never log upstream exception text, signed URLs or bearer tokens.
            logger.warning('Recording import %s needs retry (%s).', import_id, type(failure).__name__)
    return len(ids)
