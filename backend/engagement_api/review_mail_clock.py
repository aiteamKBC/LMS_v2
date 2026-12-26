"""Read change watermarks without taking ownership of the shared review outbox."""
from django.db import connection
from coach_api import graph_delivery


def claim(cursor, origin):
    # Use the existing singleton compare-and-swap. A crash leaves a short retry.
    # A burst larger than a page uses the ordinary paginated recovery path.
    cursor.execute("""WITH due AS (
        SELECT cfg.last_mail AS previous, cfg.next_discovery<=now() OR cfg.last_mail IS NULL AS sweep,
            ARRAY(SELECT source_review_id FROM "Feedback".review_feedback_outbox
                WHERE requested_at>cfg.last_mail AND requested_at<=now() LIMIT 21) AS changed,
            cfg.next_mail<=now() OR cfg.last_mail IS NULL OR EXISTS (
                SELECT FROM "Feedback".feedback_review_deliveries
                WHERE assigned_at>cfg.last_mail AND assigned_at<=now()) AS mail_due
        FROM "Coach".review_automation cfg
        WHERE singleton AND origin=%s AND mail_from<=now() AND activated_at<=now())
        UPDATE "Coach".review_automation cfg
        SET next_mail=now()+interval '2 minutes',last_mail=now()
        FROM due WHERE cfg.singleton AND cfg.last_mail IS NOT DISTINCT FROM due.previous
          AND cfg.origin=%s AND cfg.mail_from<=now() AND cfg.activated_at<=now()
          AND (due.mail_due OR cardinality(due.changed)>0)
        RETURNING cfg.activated_at,due.sweep OR cardinality(due.changed)>0,cfg.discovery_before,
            cfg.last_mail,CASE WHEN due.sweep OR cardinality(due.changed)>20 THEN NULL ELSE due.changed END""",
        [origin, origin])
    return cursor.fetchone()


def finish(stamp):
    # A new signal or a later claimant wins. Keep retry and unknown-outcome deadlines.
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Coach".review_automation SET next_mail=least(
            now()+%s * interval '1 second',next_discovery,
            (SELECT min(next_attempt_at) FROM "Feedback".assignment_notices
             WHERE kind='review' AND state='retry' AND reason LIKE 'learner_review:%%'),
            (SELECT min(updated_at)+interval '15 minutes' FROM "Feedback".assignment_notices
             WHERE kind='review' AND state='sending' AND reason='learner_review:claim'))
            WHERE singleton AND last_mail=%s AND next_mail=last_mail+interval '2 minutes'""", [graph_delivery.GRAPH_RECOVERY, stamp])
