"""One time-limited, basic Outlook subscription. Keep normal polling as a control."""
import hmac
import os
from hashlib import sha256


def receive(cursor, subscription_id, state_hash, item, *, reject):
    """The caller verifies the tenant and parses the ID. Never request a callback resource."""
    cursor.execute("""SELECT to_regclass('"Coach".calendar_notice_pilot') IS NOT NULL""")
    if not cursor.fetchone()[0]:
        return reject('unknown_subscription')
    cursor.execute("""SELECT state_hash,owner_hash,expires_at>now(),enabled,
        EXISTS (SELECT 1 FROM "Coach".review_automation WHERE singleton AND graph_on AND origin=%s AND origin<>'')
        FROM "Coach".calendar_notice_pilot WHERE singleton AND subscription_id=%s""",
        [os.environ.get('FRONTEND_URL', '').rstrip('/'), subscription_id])
    pilot = cursor.fetchone()
    if not pilot:
        return reject('unknown_subscription')
    if not hmac.compare_digest(pilot[0], state_hash):
        return reject('state_mismatch')
    if not pilot[2]:
        return reject('expired_pilot')
    if not pilot[3] or not pilot[4]:
        return reject('pilot_disabled')
    if item.get('lifecycleEvent'):
        if item['lifecycleEvent'] in ('subscriptionRemoved', 'reauthorizationRequired'):
            cursor.execute("""UPDATE "Coach".calendar_notice_pilot SET enabled=false
                WHERE subscription_id=%s""", [subscription_id])
        # A missed event never disables the existing calendar checks.
        return True
    data = item.get('resourceData')
    if item.get('changeType') not in ('created', 'updated', 'deleted') or not isinstance(data, dict):
        return True
    event = data.get('id')
    if not isinstance(event, str) or not event.isascii() or not 1 <= len(event) <= 1024:
        return True
    # Only digests enter the lookup. No titles, personal event IDs, payloads or
    # callback paths in logs, storage or outbound requests. Reuse review-link's
    # normal ownership, participant, cancellation and conflict checks.
    cursor.execute("""SELECT j.key
        FROM "Coach".coaching_recording_job j
        JOIN "Coach".coach_calendar_event e
          ON e.id::text=j.context->>'record'
         AND e.operation_id::text=j.context->>'operation'
         AND lower(e.owner_email)=j.owner_email AND lower(e.graph_organizer_email)=j.owner_email
         AND e.graph_immutable_event_id=j.context->>'existing'
        WHERE j.kind='review-link' AND j.state IN ('idle','queued','running')
          AND j.owner_email=j.context->>'mailbox' AND j.owner_email=j.context->>'owner'
          AND e.status='scheduled' AND e.event_type IN ('mcr','progress-review')
          AND e.graph_immutable_event_id<>''
          AND encode(sha256(convert_to(j.owner_email,'UTF8')),'hex')=%s
          AND sha256(convert_to(e.graph_immutable_event_id,'UTF8'))=%s
        LIMIT 2""", [pilot[1], sha256(event.encode('ascii')).digest()])
    jobs = cursor.fetchall()
    if len(jobs) != 1:
        return True
    # Coalesce duplicate hints. Never acquire somebody else's lease, reset a
    # failure or change the five-minute fallback for live or future bookings.
    cursor.execute("""UPDATE "Coach".coaching_recording_job
        SET next_run_at=now(), updated_at=now()
        WHERE key=%s AND kind='review-link' AND state='idle'
          AND claim IS NULL AND lease_until IS NULL AND next_run_at>now()
        RETURNING key""", [jobs[0][0]])
    woken = int(cursor.fetchone() is not None)
    cursor.execute("""UPDATE "Coach".calendar_notice_pilot SET
        matched_count=matched_count+1, wake_count=wake_count+%s, last_match_at=now()
        WHERE subscription_id=%s""", [woken, subscription_id])
    return True
