"""One short, renewable lease across ECS replicas. PostgreSQL triggers wake due work."""
from django.db import connection


def claim(owner):
    """Return legacy, standby, idle or active. Don't hold a connection during I/O."""
    if connection.vendor != 'postgresql':
        return 'legacy'
    with connection.cursor() as cursor:
        cursor.execute("""SELECT to_regclass('"Feedback".lecture_runtime') IS NOT NULL""")
        if not cursor.fetchone()[0]:
            return 'legacy'
        cursor.execute("""UPDATE "Feedback".lecture_runtime SET
            mail_owner=%s, mail_lease=now()+interval '100 seconds',
            last_mail=CASE WHEN next_mail<=now() THEN now() ELSE last_mail END,
            next_mail=CASE WHEN next_mail<=now() THEN now()+interval '2 minutes' ELSE next_mail END
          WHERE singleton AND mail_on AND (mail_owner=%s OR mail_lease IS NULL OR mail_lease<=now())
          RETURNING last_mail=now()""", [owner, owner])
        row = cursor.fetchone()
        if row:
            return 'active' if row[0] else 'idle'
        cursor.execute('SELECT mail_on FROM "Feedback".lecture_runtime WHERE singleton')
        return 'standby' if cursor.fetchone() == (True,) else 'legacy'


def finish(owner, result):
    # Retain any trigger wake that arrived during a send, and bound the
    # recovery time if the owner crashes between claiming and finishing.
    retry_soon = sum(result.values()) >= 5 or any(
        result.get(k) for k in ('failed', 'mail_not_configured', 'disabled'))
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Feedback".lecture_runtime SET next_mail=least(
             CASE WHEN next_mail=last_mail+interval '2 minutes'
                  THEN now()+interval '4 hours' ELSE next_mail END,
             CASE WHEN %s THEN now()+interval '30 seconds' ELSE 'infinity'::timestamptz END,
             (SELECT min(next_check_at) FROM "Feedback".lecture_attribution WHERE state IN ('pending','review')),
             (SELECT min(next_attempt_at) FROM "Feedback".assignment_notices
                 WHERE kind='delivery' AND state='retry' AND reason LIKE 'lecture:%%'),
             (SELECT min(updated_at)+interval '15 minutes' FROM "Feedback".assignment_notices
                 WHERE kind='delivery' AND state='sending' AND reason='lecture:claim')
           ) WHERE singleton AND mail_on AND mail_owner=%s""", [retry_soon, owner])
