"""Lightweight provider check for recordings already marked ready.

The normal Teams sync discovers new media. This reviewer only finds saved
recordings whose private copy disappeared and puts their series back in the
same leased queue; it never transfers a video itself.
"""

import logging
from datetime import datetime, timedelta, timezone

from azure.core.exceptions import ResourceNotFoundError
from django.db import connections, transaction

from ...session_archive import storage_client


log = logging.getLogger(__name__)
REVIEW_SECONDS = 5 * 60
REVIEW_BUCKETS = 12  # One small slice each pass; every old recording hourly.


def queue_missing_recording(artifact_id, series_id, container, blob_name, *, provider='azure'):
    """Mark a confirmed missing copy for repair unless another worker owns it."""
    with transaction.atomic(), connections['default'].cursor() as cursor:
        cursor.execute('''INSERT INTO curriculum.session_result_jobs(live_session_id)
            VALUES (%s) ON CONFLICT(live_session_id) DO NOTHING''', [series_id])
        cursor.execute('''SELECT r.status,r.container,r.blob_name,j.state
            FROM curriculum.session_result_archive r
            JOIN curriculum.live_session_artifacts a ON a.id=r.artifact_id
            JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id
            JOIN curriculum.session_result_jobs j ON j.live_session_id=o.live_session_id
            WHERE r.artifact_id=%s AND o.live_session_id=%s
            FOR UPDATE OF r,j SKIP LOCKED''', [artifact_id, series_id])
        row = cursor.fetchone()
        if (not row or row[0] != 'ready' or row[1] != container
                or row[2] != blob_name or row[3] == 'running'):
            return False
        # A lost provider pointer does not invalidate an existing archive or
        # previously earned viewing credit. Only a missing Azure file is failed.
        archive_update = "" if provider == 'bunny' else "status='failed',"
        cursor.execute(f'''UPDATE curriculum.session_result_archive
            SET {archive_update}last_error=%s,updated_at=now()
            WHERE artifact_id=%s''', [
                'Saved Bunny recording reference is missing; repair queued.' if provider == 'bunny'
                else 'Saved recording is missing or empty in Azure; retry queued.', artifact_id])
        cursor.execute('''UPDATE curriculum.session_result_jobs
            SET state='queued',requested_at=now(),next_attempt_at=now(),attempts=0
            WHERE live_session_id=%s''', [series_id])
    return True


def review_ready_recordings(*, now=None, full=False, page=None, failures=None):
    """Check a bounded slice; transient provider errors leave ready rows intact."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('Review time must include a timezone.')
    now = now.astimezone(timezone.utc)
    bucket = int(now.timestamp() // REVIEW_SECONDS) % REVIEW_BUCKETS
    rows = page
    if page is None:
        with connections['default'].cursor() as cursor:
            cursor.execute('''SELECT a.id,o.live_session_id,r.container,r.blob_name,a.metadata,o.scheduled_start
                FROM curriculum.session_result_archive r
                JOIN curriculum.live_session_artifacts a ON a.id=r.artifact_id
                JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id
                WHERE r.status='ready' AND a.artifact_type='recording'
                  AND (%s OR r.updated_at >= %s
                       OR mod(hashtext(a.id)::bigint + 2147483648, %s)=%s)
                ORDER BY a.id''', [full, now - timedelta(hours=6), REVIEW_BUCKETS, bucket])
            rows = cursor.fetchall()
    from time import monotonic
    # Stop between provider requests. Manual audits still visit every selected row.
    deadline = monotonic() + 30 if page is not None else None
    checked = repaired = errors = 0
    client = None
    for artifact_id, series_id, container, blob_name, *extra in rows:
        if checked and deadline is not None and monotonic() >= deadline:
            break
        checked += 1
        try:
            saved = extra[0] if extra else None
            if saved:
                from .session_bunny_policy import bunny_recording
                saved = bunny_recording(saved)
            if saved:
                if saved.get('state') != 'ready':
                    continue  # pending/failed imports already retain their retry state
                from ...session_bunny import check_saved_recording
                missing = not check_saved_recording(artifact_id, saved)
                if missing:
                    repaired += 1
                continue
            from curriculum_api.meetings.infrastructure.session_bunny_policy import recording_uses_bunny
            if recording_uses_bunny({'scheduled_start': extra[1] if len(extra) > 1 else None},
                                    {'artifact_type': 'recording'}):
                if queue_missing_recording(artifact_id, series_id, container, blob_name, provider='bunny'):
                    repaired += 1
                continue
            if not container or not blob_name:
                missing = True
            else:
                client = client or storage_client()
                blob = client.get_blob_client(container, blob_name)
                try:
                    properties = blob.get_blob_properties(logging_enable=False)
                    # The archiver will choose another path and keep the old
                    # empty blob for investigation; it never overwrites media.
                    missing = properties.size == 0
                except ResourceNotFoundError:
                    missing = True
            if missing and queue_missing_recording(artifact_id, series_id, container, blob_name):
                repaired += 1
        except Exception as failure:
            errors += 1
            if failures is not None:
                failures.append(str(artifact_id))
            log.warning('Session recording review failed for %s (%s).', artifact_id, type(failure).__name__)
    return {'checked': checked, 'queued': repaired, 'errors': errors}


def review_due_page(limit=25):
    """One owner per page, including across restarts. Retry transient misses once."""
    from coach_api.graph_delivery import SWEEP
    from engagement_api import worker_clock
    limit = max(1, min(25, int(limit)))
    page = worker_clock.claim('integrity')
    if not page:
        return {'checked': 0, 'queued': 0, 'errors': 0}, worker_clock.delay('integrity')
    after = page.checkpoint.get('after', '')
    retry = page.checkpoint.get('retry')
    with connections['default'].cursor() as cursor:
        predicate = 'a.id=ANY(%s)' if retry else 'a.id>%s'
        cursor.execute(f"""SELECT a.id,o.live_session_id,r.container,r.blob_name,a.metadata,o.scheduled_start
            FROM curriculum.session_result_archive r
            JOIN curriculum.live_session_artifacts a ON a.id=r.artifact_id
            JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id
            WHERE r.status='ready' AND a.artifact_type='recording' AND {predicate}
            ORDER BY a.id LIMIT %s""", [retry or after, 25 if retry else limit])
        rows = cursor.fetchall()
    failures = []
    result = review_ready_recordings(page=rows, failures=failures)
    count = result['checked']
    if not retry:
        after = rows[count-1][0] if count and (count < len(rows) or len(rows) == limit) else ''
    remaining = [str(row[0]) for row in rows[count:]] if retry else failures
    if remaining:
        delay = 5 if retry else 120
        saved = page.finish(delay, after=after, retry=remaining)
    elif after:
        delay = 5
        saved = page.finish(delay, after=after)
    else:
        delay = SWEEP
        saved = page.finish(delay)
    return result, delay if saved else worker_clock.delay('integrity')
