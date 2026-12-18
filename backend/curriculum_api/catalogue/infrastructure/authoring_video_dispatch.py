"""Dispatch explicitly requested authoring imports, independently of recordings.

The in-memory queue contains only IDs supplied by a committed save or a scoped
status request. It drains and exits; there is no timer or database discovery.
Durable import rows and the existing processor's leases remain authoritative.
"""
import logging
import threading

from django.db import close_old_connections
from django.db.models import Q
from django.utils import timezone

from ...models import CurriculumVideoImport


logger = logging.getLogger(__name__)
AUTHORING_KINDS = ('module', 'template', 'free_course')
PENDING_STATES = ('queued', 'uploading', 'processing')
_lock = threading.Lock()
_pending = {}
_scheduled = set()
_running = False


def _record_failure(import_ids, failure):
    # Exception messages may contain upstream URLs or credentials.
    logger.error('Selected authoring video work could not run (%s).', type(failure).__name__)
    try:
        CurriculumVideoImport.objects.filter(
            pk__in=import_ids, target_kind__in=AUTHORING_KINDS, status='queued',
        ).filter(Q(lease_until__isnull=True) | Q(lease_until__lte=timezone.now())).update(
            status='failed', error='Video copying could not start. Save this video again to retry.',
            updated_at=timezone.now(),
        )
    except Exception as recording_failure:
        logger.error('Authoring video failure could not be recorded (%s).', type(recording_failure).__name__)


def process_selected(import_ids):
    """Process this bounded set only, retaining the processor's shared leases."""
    from ...video_imports import process

    ids = tuple(dict.fromkeys(str(value) for value in import_ids))
    if not ids:
        return 0
    eligible = set(str(value) for value in CurriculumVideoImport.objects.filter(
        pk__in=ids, target_kind__in=AUTHORING_KINDS, status__in=PENDING_STATES,
    ).filter(Q(lease_until__isnull=True) | Q(lease_until__lte=timezone.now())).values_list('pk', flat=True))
    for import_id in ids:
        if import_id not in eligible:
            continue
        try:
            process(import_id)
        except Exception as failure:
            _record_failure((import_id,), failure)
    return len(eligible)


def _work():
    global _running
    while True:
        with _lock:
            if not _pending:
                _running = False
                return
            ids = tuple(_pending)
            _pending.clear()
        try:
            close_old_connections()
            process_selected(ids)
        except Exception as failure:
            _record_failure(ids, failure)
        finally:
            try:
                close_old_connections()
            except Exception as failure:
                logger.error('Authoring video connection cleanup failed (%s).', type(failure).__name__)
            with _lock:
                _scheduled.difference_update(ids)


def wake_authoring_worker(import_ids):
    """Coalesce duplicate notifications; never drop new IDs while work is busy."""
    global _running
    ids = tuple(dict.fromkeys(str(value) for value in import_ids))
    if not ids:
        return
    from ...video_imports import enabled

    if not enabled():
        return
    with _lock:
        for import_id in ids:
            if import_id not in _scheduled:
                _pending[import_id] = None
                _scheduled.add(import_id)
        if _running or not _pending:
            return
        _running = True
    try:
        threading.Thread(target=_work, name='curriculum-authoring-video', daemon=True).start()
    except Exception as failure:
        with _lock:
            _running = False
        # The IDs remain pending for the next explicit save/status request.
        logger.error('Authoring video worker could not start (%s).', type(failure).__name__)
