"""One short, renewable lease across ECS replicas. PostgreSQL triggers wake due work."""
import os

from django.conf import settings
from django.db import connection
from curriculum_api.lecture_events import installed
from coach_api import graph_delivery


MIN_MAIL_WAIT_SECONDS = 30


def claim(owner):
    """Return legacy, standby, idle or active. Don't hold a connection during I/O."""
    if connection.vendor != 'postgresql':
        return 'legacy'
    with connection.cursor() as cursor:
        if not installed(cursor):
            return 'legacy'
        cursor.execute("""WITH claimed AS (
            UPDATE "Feedback".lecture_runtime SET
                mail_owner=%s, mail_lease=now()+interval '100 seconds',
                last_mail=CASE WHEN next_mail<=now() THEN now() ELSE last_mail END,
                next_mail=CASE WHEN next_mail<=now() THEN now()+interval '2 minutes' ELSE next_mail END
            WHERE singleton AND mail_on AND (mail_owner=%s OR mail_lease IS NULL OR mail_lease<=now())
            RETURNING CASE WHEN last_mail=now() THEN 'active' ELSE 'idle' END AS mode
        )
        SELECT coalesce((SELECT mode FROM claimed), CASE WHEN EXISTS (
            SELECT FROM "Feedback".lecture_runtime WHERE singleton AND mail_on
        ) THEN 'standby' ELSE 'legacy' END)""", [owner, owner])
        return cursor.fetchone()[0]


def idle_delay(*, standby=False):
    # Check for missed events at shared UTC boundaries, including when Valkey is
    # disconnected. A known lecture or review deadline can wake us sooner.
    with connection.cursor() as cursor:
        cursor.execute("""SELECT extract(epoch FROM least(l.next_mail,
            CASE WHEN %s AND r.origin=%s AND r.mail_from<=now() AND r.activated_at<=now() THEN r.next_mail END)-now()),
            extract(epoch FROM now()), extract(epoch FROM l.mail_lease-now())
            FROM "Feedback".lecture_runtime l LEFT JOIN "Coach".review_automation r ON r.singleton
            WHERE l.singleton""", [settings.LEARNER_FEEDBACK_ENABLED and settings.LEARNER_NON_LECTURE_FEEDBACK_ENABLED,
                                   os.environ.get('FRONTEND_URL', '').rstrip('/')])
        row = cursor.fetchone()
    if not row or row[0] is None:
        return MIN_MAIL_WAIT_SECONDS
    deadline_in, observed_at, lease_in = row
    recovery_period = graph_delivery.GRAPH_RECOVERY
    recovery_in = recovery_period - float(observed_at) % recovery_period
    delay = min(float(deadline_in), recovery_in)
    # A standby timer cannot take over until the current worker's lease ends.
    if standby and lease_in is not None:
        delay = max(delay, float(lease_in))
    return max(MIN_MAIL_WAIT_SECONDS, min(recovery_period, delay))


def finish(owner, result, *, retry_soon=False):
    # Retain any trigger wake that arrived during a send, and bound the
    # recovery time if the owner crashes between claiming and finishing.
    retry_soon = retry_soon or sum(result.values()) >= 5 or any(
        result.get(k) for k in ('failed', 'mail_not_configured', 'disabled'))
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Feedback".lecture_runtime SET next_mail=least(
             CASE WHEN next_mail=last_mail+interval '2 minutes'
                  THEN to_timestamp((floor(extract(epoch FROM now()) / %(period)s)+1) * %(period)s)
                  ELSE next_mail END,
             CASE WHEN %(retry_soon)s THEN now()+interval '30 seconds' ELSE 'infinity'::timestamptz END,
             (SELECT min(next_check_at) FROM "Feedback".lecture_attribution WHERE state IN ('pending','review')),
             (SELECT min(next_attempt_at) FROM "Feedback".assignment_notices
                 WHERE kind='delivery' AND state='retry' AND reason LIKE 'lecture:%%'),
             (SELECT min(updated_at)+interval '15 minutes' FROM "Feedback".assignment_notices
                 WHERE kind='delivery' AND state='sending' AND reason='lecture:claim')
           ) WHERE singleton AND mail_on AND mail_owner=%(owner)s""",
                       dict(period=graph_delivery.GRAPH_RECOVERY, retry_soon=retry_soon, owner=owner))
