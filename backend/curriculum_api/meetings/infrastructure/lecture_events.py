"""Durable webhook inbox. SQS transports only opaque keys. Re-use existing job leases."""
from contextlib import contextmanager
from functools import lru_cache
import logging
import re

from django.db import connection, transaction

log = logging.getLogger("curriculum_api.lecture_events")
QUEUE_PREFIX = 'lecture.v1:'


def installed(cursor):
    cursor.execute("""SELECT to_regclass('"Feedback".lecture_runtime') IS NOT NULL""")
    return cursor.fetchone()[0]


@lru_cache(maxsize=1)
def _queue(name):
    import boto3
    from botocore.config import Config
    client = boto3.client('sqs', config=Config(connect_timeout=2, read_timeout=4,
                                              retries={'total_max_attempts': 1}))
    return client, client.get_queue_url(QueueName=name)['QueueUrl']


def _promote(key):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("""SELECT series_id,kind,asset_id FROM "Feedback".lecture_events
            WHERE event_key=%s AND completed_at IS NULL FOR UPDATE""", [key])
        row = cursor.fetchone()
        if not row:
            return
        series, kind, asset = row
        if kind == 'bunny':
            # Never authorise publication on a callback. The existing worker re-reads
            # Bunny, rechecks the lease, identity, metadata and playback readiness.
            cursor.execute("""UPDATE public.curriculum_video_import
                SET scope=scope #- '{recording_retry,next_at}'
                WHERE id=%s AND target_kind='live_session' AND target_id=%s
                AND status='processing' AND (lease_until IS NULL OR lease_until<=now())""",
                [asset, series])
        else:
            # A notification arriving during a run must schedule a second pass
            # without deleting the current lease or cancelling a manual refresh.
            cursor.execute("""INSERT INTO curriculum.session_result_jobs(live_session_id)
                SELECT id FROM curriculum.live_sessions WHERE id=%s AND status='active'
                ON CONFLICT(live_session_id) DO UPDATE SET
                    state=CASE WHEN session_result_jobs.state='running' THEN 'running' ELSE 'queued' END,
                    requested_at=clock_timestamp(),
                    attempts=CASE WHEN session_result_jobs.state='running' THEN session_result_jobs.attempts ELSE 0 END,
                    next_attempt_at=CASE WHEN session_result_jobs.state='running'
                       THEN session_result_jobs.next_attempt_at ELSE now() END""", [series])
        cursor.execute('UPDATE "Feedback".lecture_events SET completed_at=now() WHERE event_key=%s', [key])


def _receive(client, url):
    result = client.receive_message(QueueUrl=url, MaxNumberOfMessages=10, WaitTimeSeconds=1)
    for msg in result.get('Messages', []):
        body = msg.get('Body', '')
        if not re.fullmatch(QUEUE_PREFIX.replace('.', r'\.') + '[0-9a-f]{64}', body):
            log.warning('Unexpected payload on lecture queue. Leaving it unacknowledged.')
            continue
        _promote(body[len(QUEUE_PREFIX):])
        client.delete_message(QueueUrl=url, ReceiptHandle=msg['ReceiptHandle'])


def drain(queue_name):
    # Bound work per pass. If the queue is unavailable the inbox remains the
    # source of truth, including a crash between enqueue and acknowledgement.
    with connection.cursor() as cursor:
        cursor.execute("""SELECT event_key,dispatched_at IS NULL,created_at<=now()-interval '5 minutes'
            FROM "Feedback".lecture_events
            WHERE completed_at IS NULL ORDER BY created_at LIMIT 50""")
        rows = cursor.fetchall()
    keys = [key for key, unsent, _ in rows if unsent]
    fallback = {key for key, _, expired in rows if expired or not queue_name}
    if queue_name and rows:
        try:
            client, url = _queue(queue_name)
            for i in range(0, len(keys), 10):
                result = client.send_message_batch(QueueUrl=url, Entries=[
                    {'Id': key, 'MessageBody': QUEUE_PREFIX + key} for key in keys[i:i+10]])
                delivered = [item['Id'] for item in result.get('Successful', [])]
                with connection.cursor() as cursor:
                    cursor.execute("""UPDATE "Feedback".lecture_events SET dispatched_at=now()
                        WHERE event_key=ANY(%s)""", [delivered])
                if result.get('Failed'):
                    log.warning('Partial lecture queue failure. Falling back to the inbox.')
                    fallback.update(item['Id'] for item in result['Failed'])
            _receive(client, url)
        except Exception as exc:
            log.warning('Lecture queue unavailable (%s). Draining the inbox.', type(exc).__name__)
            fallback.update(key for key, _, _ in rows)
    for key in fallback:
        try:
            _promote(key)
        except Exception as exc:
            log.warning('Lecture event retained for retry (%s).', type(exc).__name__)


def service():
    """Called only on the dedicated scheduled worker, never in a browser request."""
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cursor:
        if not installed(cursor):
            return
        cursor.execute('SELECT events_on,graph_on,queue_name FROM "Feedback".lecture_runtime WHERE singleton')
        row = cursor.fetchone()
    if not row:
        return
    if row[0] or row[1]:
        drain(row[2])
    if row[1]:
        from curriculum_api.meetings.infrastructure.lecture_subscriptions import maintain
        maintain()
    return row[0]


@contextmanager
def discovery(cursor, event_mode):
    """The safety sweep and its clock commit together. Manual requests stay scoped."""
    if not event_mode:
        yield True
        return
    with transaction.atomic():
        cursor.execute('SELECT events_on,next_sweep<=now() FROM "Feedback".lecture_runtime WHERE singleton FOR UPDATE')
        row = cursor.fetchone()
        if not row or not row[0]:
            yield True
            return
        yield row[1]
        if row[1]:
            cursor.execute("""UPDATE "Feedback".lecture_runtime SET
                last_sweep=now(),next_sweep=now()+interval '4 hours' WHERE singleton""")
            cursor.execute("""DELETE FROM "Feedback".lecture_events WHERE completed_at<now()-interval '14 days'""")
            cursor.execute("""DELETE FROM "Feedback".lecture_subscriptions WHERE expires_at<now()-interval '1 day'""")
