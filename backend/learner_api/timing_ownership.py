"""Learner-wide interval ownership in the existing timing draft store.

Reserved ``ownership:v1:`` records contain verification evidence, never hours
ledger entries. Ordinary signed-session draft IDs and lease windows are intact.
The caller supplies a PostgreSQL transaction; ownership is serialized across
workers by an advisory transaction lock and the existing draft primary key.
"""
import hashlib
import json
from contextlib import contextmanager
from datetime import datetime, timezone

LEASE_MS = 90_000
DAY_MS = 86_400_000


class OwnershipError(ValueError):
    pass


def merged(intervals):
    result = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if result and start <= result[-1][1]:
            result[-1][1] = max(end, result[-1][1])
        else:
            result.append([start, end])
    return result


def difference(intervals, occupied):
    result = []
    occupied = merged(occupied)
    for left, right in merged(intervals):
        for start, end in occupied:
            if end <= left:
                continue
            if start >= right:
                break
            if start > left:
                result.append([left, start])
            left = max(left, end)
            if left >= right:
                break
        if left < right:
            result.append([left, right])
    return result


def intersection(intervals, allowed):
    return merged([[max(a, c), min(b, d)] for a, b in intervals for c, d in allowed
                   if max(a, c) < min(b, d)])


def milliseconds(at):
    if at.tzinfo is None or at.utcoffset() is None:
        raise OwnershipError('An aware server instant is required.')
    return int(at.timestamp() * 1000)


def identity(kind, learner_id):
    if kind not in {'commercial', 'apprenticeship', 'personal'} or not str(learner_id):
        raise OwnershipError('A verified learner identity is required.')
    # Both programme types use the same Created_users identity space. A type
    # change or another route must not create a second ownership namespace.
    namespace = 'personal' if kind == 'personal' else 'learner'
    return hashlib.sha256(f'{namespace}:{learner_id}'.encode()).hexdigest()[:32]


def _key(owner, day):
    return f'ownership:v1:{owner}:{day}'


@contextmanager
def checkpoint(cursor):
    """Reuse locked rows only within this one existing database transaction.

    No process lock or cross-request cache: the advisory transaction lock and
    row locks remain authoritative. Ordinary standalone calls are unchanged.
    """
    if getattr(cursor, '_ownership_checkpoint', None) is not None:
        raise OwnershipError('Nested ownership checkpoint.')
    cursor._ownership_checkpoint = {'locked': set(), 'rows': {}, 'dirty': {}}
    try:
        yield
        _flush(cursor)
    finally:
        del cursor._ownership_checkpoint


def _flush(cursor):
    batch = getattr(cursor, '_ownership_checkpoint', None)
    if batch:
        for (owner, day), (state, now) in batch['dirty'].items():
            _write(cursor, owner, day, state, now)
        batch['dirty'].clear()


def _lock(cursor, owner):
    connection = cursor.connection
    status = getattr(getattr(connection, 'info', None), 'transaction_status', None)
    if status is None and hasattr(connection, 'get_transaction_status'):
        status = connection.get_transaction_status()
    # With autocommit, a per-statement advisory lock would be released before
    # the evidence read/write and silently lose cross-worker protection.
    if connection.autocommit and status != 2:  # psycopg/psycopg2 INTRANS
        raise OwnershipError('Timing ownership requires a transaction.')
    batch = getattr(cursor, '_ownership_checkpoint', None)
    if batch is not None and owner in batch['locked']:
        return  # PostgreSQL retains this lock until the surrounding transaction ends.
    cursor.execute("SELECT current_setting('transaction_isolation')")
    if cursor.fetchone()[0] != 'read committed':
        raise OwnershipError('Timing ownership requires READ COMMITTED.')
    cursor.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))', ['timing:' + owner])
    if not cursor.fetchone()[0]:
        from .time_tracking import TrackingSessionError
        raise TrackingSessionError('Another timing save is in progress. Your intervals are kept; retry shortly.',
                                   code='timing_busy')
    if batch is not None:
        batch['locked'].add(owner)


def _load(cursor, owner, day, now, create=True):
    key = _key(owner, day)
    batch = getattr(cursor, '_ownership_checkpoint', None)
    if batch is not None and key in batch['rows']:
        return batch['rows'][key]
    if create:
        cursor.execute('''INSERT INTO learner_activity_timing_drafts
            (session_id,token_hash,started_at,windows,elapsed_seconds,updated_at)
            VALUES(%s,%s,%s,%s::jsonb,0,%s) ON CONFLICT(session_id) DO NOTHING''',
            [key, owner, datetime.fromtimestamp(day * DAY_MS / 1000, timezone.utc),
             json.dumps({'version': 1, 'sessions': {}}), now])
    cursor.execute('SELECT token_hash,windows FROM learner_activity_timing_drafts WHERE session_id=%s FOR UPDATE', [key])
    row = cursor.fetchone()
    if row is None:
        return None
    value = json.loads(row[1]) if isinstance(row[1], str) else row[1]
    if row[0] != owner or not isinstance(value, dict) or value.get('version') != 1:
        raise OwnershipError('Timing ownership evidence needs review.')
    if batch is not None:
        batch['rows'][key] = value
    return value


def _save(cursor, owner, day, state, now):
    batch = getattr(cursor, '_ownership_checkpoint', None)
    if batch is not None:
        batch['dirty'][owner, day] = (state, now)
        return
    _write(cursor, owner, day, state, now)


def _write(cursor, owner, day, state, now):
    cursor.execute('UPDATE learner_activity_timing_drafts SET windows=%s::jsonb,updated_at=%s WHERE session_id=%s',
                   [json.dumps(state, separators=(',', ':')), now, _key(owner, day)])


def _session(state, session_id, token_hash, page):
    existing = state['sessions'].get(session_id)
    if existing is None:
        existing = {'token': token_hash, 'page': page, 'leases': [], 'grants': []}
        state['sessions'][session_id] = existing
    if existing['token'] != token_hash or existing['page'] != page:
        raise OwnershipError('Timing evidence does not match the signed session.')
    return existing


def reserve(cursor, *, kind, learner_id, session_id, token_hash, now, page=False, active=True, producer=None, playback=False):
    """Renew online observation eligibility, or release future reservations.

    Expired gaps are never filled retrospectively. An ordinary activity's
    lease blocks page-reading credit even before its next observation arrives.
    """
    owner = identity(kind, learner_id)
    _lock(cursor, owner)
    start = milliseconds(now)
    end = start + LEASE_MS
    for day in range(start // DAY_MS, end // DAY_MS + 1):
        state = _load(cursor, owner, day, now)
        current = _session(state, session_id, token_hash, page)
        if playback:
            # Online eligibility is separate from an active reservation. A ready,
            # paused video must not consume time or block another activity.
            current['playbackWindows'] = merged(current.get('playbackWindows', []) +
                [[max(start, day * DAY_MS), min(end, (day + 1) * DAY_MS)]])
        producers = current.setdefault('producers', {})
        participant = producer or session_id
        if producer:
            producers.pop(session_id, None)  # Initial reservation becomes an observed client lease.
        if active:
            producers[participant] = [max(start, day * DAY_MS), min(end, (day + 1) * DAY_MS)]
        else:
            producers.pop(participant, None)
        current['leases'] = merged([[a, min(b, start)] for a,b in current['leases']]
                                   + [span for span in producers.values() if span[1] > start])
        _save(cursor, owner, day, state, now)


def observe(cursor, *, kind, learner_id, session_id, token_hash, started_at, now, intervals, page=False, playback=False):
    """Claim previously reserved active intervals once across all sessions.

    Requests carry signed-start-relative millisecond intervals. They may replay
    older batches; set union preserves the receipt without a second grant.
    This function never modifies an existing grant or a canonical credit.
    """
    if not isinstance(intervals, list) or len(intervals) > 256:
        raise OwnershipError('Supply at most 256 active intervals.')
    start, end = milliseconds(started_at), milliseconds(now)
    absolute = []
    for pair in intervals:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or any(type(v) is not int for v in pair):
            raise OwnershipError('Active intervals must contain integer millisecond bounds.')
        a, b = pair
        if a < 0 or b <= a or start + b > end:
            raise OwnershipError('Active interval is outside the signed server session.')
        absolute.append([start + a, start + b])
    absolute = merged(absolute)
    owner = identity(kind, learner_id)
    _lock(cursor, owner)
    days = sorted({day for a, b in absolute for day in range(a // DAY_MS, (b - 1) // DAY_MS + 1)})
    if len(days) > 32:
        raise OwnershipError('Reconnect before submitting this timing range.')
    granted = []
    for day in days:
        state = _load(cursor, owner, day, now, create=False)
        if state is None:
            continue  # No server lease: cannot invent evidence for offline time.
        current = _session(state, session_id, token_hash, page)
        allowed = current['leases']
        if playback:
            allowed = merged(allowed + current.get('playbackWindows', []))
        requested = intersection(absolute, allowed)
        occupied = []
        for other_id, other in state['sessions'].items():
            if other_id == session_id:
                continue
            occupied.extend(other['grants'])
            if page and not other['page']:
                occupied.extend(other['leases'])
        current['grants'] = merged(current['grants'] + difference(requested, occupied))
        granted.extend(intersection(absolute, current['grants']))
        _save(cursor, owner, day, state, now)
    return merged(granted)


def verified_intervals(cursor, *, kind, learner_id, session_id, token_hash, started_at, now, page=False):
    """Read the same immutable owned intervals used by observation receipts."""
    owner = identity(kind, learner_id)
    _lock(cursor, owner)
    # A checkpoint owns these rows until commit. Overlay its pending grants
    # instead of writing, rereading and writing the same row again.
    batch = getattr(cursor, '_ownership_checkpoint', None)
    cursor.execute('SELECT session_id,windows FROM learner_activity_timing_drafts WHERE session_id LIKE %s ORDER BY session_id',
                   [f'ownership:v1:{owner}:%'])
    result = []
    start, end = milliseconds(started_at), milliseconds(now)
    for key, value in cursor.fetchall():
        if batch is not None and key in batch['rows']:
            value = batch['rows'][key]
        state = json.loads(value) if isinstance(value, str) else value
        if not isinstance(state, dict) or state.get('version') != 1:
            raise OwnershipError('Timing ownership evidence needs review.')
        current = state['sessions'].get(session_id)
        if current:
            if current['token'] != token_hash or current['page'] != page:
                raise OwnershipError('Timing evidence does not match the signed session.')
            result.extend(intersection(current['grants'], [[start, end]]))
    return merged(result)


def other_activity_active(cursor, *, kind, learner_id, now):
    owner = identity(kind, learner_id)
    _lock(cursor, owner)
    at = milliseconds(now)
    state = _load(cursor, owner, at//DAY_MS, now, create=False)
    return bool(state and any(not session['page'] and any(a <= at < b for a,b in session['leases'])
                              for session in state['sessions'].values()))
