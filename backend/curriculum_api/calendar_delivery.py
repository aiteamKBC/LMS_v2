"""Route Outlook changes to the same verified calendar and people readers as the staff UI."""
from datetime import timedelta
from hashlib import sha256
import logging
import os
from time import monotonic
from urllib.parse import quote
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from coach_api import graph_delivery as delivery
from config.observability import metric_event
from .graph_watches import owner_key, watch_calendar
from .lecture_notifications import fingerprint
from .lecture_subscriptions import callback_url

log = logging.getLogger(__name__)


def hint(cursor, owner, event):
    # No remote IDs, staff addresses or event content enter this queue. One row
    # per series coalesces a burst. Changes during a claim require a second read.
    cursor.execute("""UPDATE "Feedback".series_refresh SET generation=generation+1,
        last_notice=clock_timestamp(),due_at=CASE WHEN attempts=0 THEN least(due_at,now()) ELSE due_at END
        WHERE owner_hash=%s AND (%s='*' OR %s=ANY(event_hashes))""", [owner, event, event])
    return cursor.rowcount


def _register(cursor):
    # This scan is local. Only a new/rebound series or a due recovery reads Graph.
    cursor.execute("""UPDATE "Feedback".graph_discovery SET roster_scan=now()+interval '15 minutes'
        WHERE singleton AND roster_scan<=now() RETURNING singleton""")
    if not cursor.fetchone():
        return
    cursor.execute("""SELECT s.id,lower(trim(s.organizer_email)),s.graph_event_id,s.online_meeting_id,
        s.calendar_series,s.meeting_type,s.join_url
        FROM curriculum.live_sessions s
        JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
        WHERE m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted,false)
          AND coalesce(s.online_meeting_id,'')<>'' AND coalesce(s.join_url,'')<>''
          AND coalesce(s.organizer_email,'')<>''
          AND ((s.status='active' AND (s.start_datetime>=timezone('UTC',now())-interval '1 day'
            OR EXISTS (SELECT FROM curriculum.live_session_occurrences o WHERE o.live_session_id=s.id
              AND o.status NOT IN ('cancelled','deleted','superseded')
              AND o.scheduled_end>=timezone('UTC',now())-interval '1 day')))
            OR (s.status='week-meeting' AND s.meeting_type='week-additional'
                AND s.start_datetime>=timezone('UTC',now())-interval '1 day'
                AND EXISTS (SELECT FROM curriculum.components c
                    WHERE c.module_catalogue_id=s.module_catalogue_id AND c.deleted_at IS NULL
                    AND NOT coalesce(c.is_programme_deleted,false)
                    AND c.settings_json->>'extraTeamsLiveSessionId'=s.id)))""")
    desired = {sid: (owner_key(owner), fingerprint(owner, *identity))
               for sid, owner, *identity in cursor.fetchall()}
    cursor.execute('SELECT series_id,binding FROM "Feedback".series_refresh')
    saved = dict(cursor.fetchall())
    stale = list(saved.keys() - desired.keys())
    if stale:
        cursor.execute('DELETE FROM "Feedback".series_refresh WHERE series_id=ANY(%s)', [stale])
    changed = [(sid, owner, version) for sid, (owner, version) in desired.items() if saved.get(sid) != version]
    if changed:
        cursor.execute("""INSERT INTO "Feedback".series_refresh AS q(series_id,owner_hash,binding)
            SELECT * FROM unnest(%s::text[],%s::text[],%s::text[])
            ON CONFLICT(series_id) DO UPDATE SET binding=excluded.binding,owner_hash=excluded.owner_hash,
              generation=q.generation+1,due_at=now(),event_hashes='{}',attempts=0,reason='',last_success=NULL
            WHERE q.binding<>excluded.binding""", [list(c) for c in zip(*changed)])


def _event_hashes(request, owner, ids):
    # Curriculum stores normal Outlook IDs. Resolve them in the organizer's
    # mailbox. Coach calendar subscriptions already use ImmutableId.
    converted = {}
    for offset in range(0, len(ids), 500):
        batch = ids[offset:offset+500]
        response = request('POST', f"users/{quote(owner, safe='')}/translateExchangeIds", payload={
            'inputIds': batch, 'sourceIdType': 'restId', 'targetIdType': 'restImmutableEntryId'})
        for item in response.get('value', []):
            source, target = item.get('sourceId'), item.get('targetId')
            if source not in batch or source in converted or not isinstance(target, str) or not target:
                raise ValueError('Ambiguous Outlook identity.')
            converted[source] = target
    if len(converted) != len(ids) or len(set(converted.values())) != len(ids):
        raise ValueError('Incomplete Outlook identity mapping.')
    return sorted({sha256(value.encode('ascii')).hexdigest() for value in converted.values()})


def _bindings(series, rows, snapshot):
    roots = series.get('calendar_series') or []
    ids = {series.get('graph_event_id'), *(root.get('eventId') for root in roots)}
    saved = snapshot.get('occurrences') or {}
    for row in rows:
        if row.get('status') == 'scheduled':
            ids.update([row.get('graph_event_id'), saved.get(row['id'], {}).get('eventId')])
    return sorted(value for value in ids if value)


def _refresh(sid, owner_hash, hashes):
    from coach_api.views import microsoft_graph_request
    from .teams_calendar_state import load_calendar_state, reconcile_calendar
    from .teams_people_refresh import refresh_people

    series, rows, previous = load_calendar_state(sid)
    owner = str(series['organizer_email']).strip().casefold()
    if not owner or owner_key(owner) != owner_hash:
        raise ValueError('Calendar scope changed.')
    if series.get('meeting_type') == 'linked-external':
        # Delegated access is never silently substituted with app access.
        refresh_people(sid)
        return []
    if series.get('status') not in ('active', 'week-meeting') or not series.get('graph_event_id'):
        raise ValueError('Unverified calendar scope.')
    try:
        with connection.cursor() as cursor:
            watch_calendar(cursor, microsoft_graph_request, owner, owner, callback_url(), timezone.now())
    except DatabaseError:
        raise
    except Exception as exc:
        # A missing subscription grant must not suppress an authorized fallback read.
        # The renewal guard owns the separate retry clock and coverage alarm.
        log.warning('Using calendar reconciliation while watch is unavailable (%s).', type(exc).__name__)
    ids = _bindings(series, rows, previous)
    if series['status'] == 'active' and rows:
        outcome = reconcile_calendar(sid, apply_moves=True)
        if outcome.get('seriesCancelledInMicrosoft') or len(outcome['cancelledSessions']) == len(rows):
            return hashes
        series, rows, snapshot = load_calendar_state(sid)
        if owner_key(series['organizer_email'].strip().casefold()) != owner_hash:
            raise ValueError('Calendar owner changed.')
        updated = _bindings(series, rows, snapshot)
        if ids != updated:
            ids, hashes = updated, []
    refresh_people(sid)
    return hashes or _event_hashes(microsoft_graph_request, owner, ids)


def _claim():
    lease = uuid4()
    with connection.cursor() as cursor:
        cursor.execute("""WITH work AS (SELECT series_id FROM "Feedback".series_refresh
            WHERE due_at<=now() AND (lease_until IS NULL OR lease_until<=now())
            ORDER BY due_at,series_id LIMIT 1 FOR UPDATE SKIP LOCKED)
            UPDATE "Feedback".series_refresh q SET lease=%s,lease_until=now()+interval '10 minutes'
            FROM work WHERE q.series_id=work.series_id
            RETURNING q.series_id,q.owner_hash,q.event_hashes,q.generation,q.attempts,q.lease""", [lease])
        return cursor.fetchone()


def _finish(job, hashes, error):
    from curriculum_api.recording_backoff import retry_delay
    sid, _, _, generation, attempts, lease = job
    if error:
        seconds = retry_delay(attempts+1, identity=sid, minimum=120, maximum=delivery.SWEEP, failure=error)
        if attempts >= 3:
            seconds = max(seconds, delivery.SWEEP)
        log.warning('Curriculum calendar check deferred (%s, attempt %d).', type(error).__name__, attempts+1)
    else:
        seconds = delivery.GRAPH_RECOVERY
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Feedback".series_refresh SET lease=NULL,lease_until=NULL,
            due_at=CASE WHEN generation<>%s AND NOT %s THEN now() ELSE now()+%s END,
            attempts=CASE WHEN %s THEN attempts+1 ELSE 0 END,
            last_failure=CASE WHEN %s THEN now() ELSE last_failure END,
            last_success=CASE WHEN %s THEN last_success ELSE now() END,
            event_hashes=CASE WHEN generation=%s AND NOT %s THEN %s::text[] ELSE event_hashes END,
            reason=%s WHERE series_id=%s AND lease=%s""",
            [generation, bool(error), timedelta(seconds=seconds), bool(error), bool(error), bool(error),
             generation, bool(error), hashes, 'verification_failed' if error else '', sid, lease])
    metric_event('graph_series_refresh', outcome='deferred' if error else 'verified', retry_seconds=seconds)


def process(limit):
    origin = os.environ.get('FRONTEND_URL', '').rstrip('/')
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("""SELECT l.graph_on AND r.graph_on AND r.origin=%s AND r.origin<>''
            FROM "Feedback".lecture_runtime l CROSS JOIN "Coach".review_automation r
            WHERE l.singleton AND r.singleton""", [origin])
        if cursor.fetchone() != (True,):
            return None
        _register(cursor)
    checked = failed = 0
    deadline = monotonic() + 30
    while checked + failed < max(1, min(limit, 100)) and monotonic() < deadline:
        job = _claim()
        if not job:
            break
        try:
            with delivery.job_scope('calendar', job[0], job[4]+1):
                hashes = _refresh(*job[:3])
        except Exception as error:
            _finish(job, [], error)
            failed += 1
        else:
            _finish(job, hashes, None)
            checked += 1
    return {'checked': checked, 'failed': failed}
