"""Saved recording watch evidence: which recordings a learner watched to the end.

Read-only. The recording views pass their own ``read`` and media policy in, so
the HTTP half and the register share one rule.
"""
from ...meetings.domain.session_media_policy import hidden_artifact_ids
from ...session_results import read as read_rows
from .recording_reads import FULL_WATCH_SLACK_RATIO, FULL_WATCH_SLACK_SECONDS, _SHARED_RECORDINGS, _recording_identity

VIEWS_TABLE = 'curriculum.live_session_recording_views'


def _recording_rows(ids, read):
    """``{occurrence_id: [recording row, ...]}`` for ``ids``."""
    shared = getattr(_SHARED_RECORDINGS, 'rows', None)
    missing = [value for value in ids if shared is None or value not in shared]
    by_occurrence = {}
    if missing:
        # Retain transcript identity for unready transcript-only occurrences,
        # but never transfer transcript bodies, timelines or archive payloads.
        for row in read('''SELECT a.id,a.occurrence_id,a.artifact_type,a.created_at,
            CASE WHEN a.artifact_type='recording' THEN a.metadata ELSE NULL END AS metadata,
            r.status AS archive_status,r.updated_at AS archive_updated_at,o.scheduled_start
            FROM curriculum.live_session_artifacts a
            JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id
            LEFT JOIN curriculum.session_result_archive r ON r.artifact_id=a.id
            WHERE a.occurrence_id = ANY(%s)
            ''', [missing]):
            by_occurrence.setdefault(row['occurrence_id'], []).append(row)
    if shared is None:
        return by_occurrence
    for value in missing:
        shared[value] = by_occurrence.get(value, [])
    return {value: shared[value] for value in ids if shared[value]}


def _watch_rows(kind, learner_id, ids, read):
    """``{artifact_id: view row}`` of this learner's watch progress on ``ids``.

    Inside shared_recording_reads() each occurrence's views are read once for
    every learner (artifact, kind and learner are unique together) and this
    learner's are picked out; otherwise only this learner's are read.
    """
    shared = getattr(_SHARED_RECORDINGS, 'rows', None)
    if shared is None:
        return {row['artifact_id']: row for row in read(f'''SELECT artifact_id, watched_seconds, duration_seconds, last_heartbeat_at
            FROM {VIEWS_TABLE} WHERE learner_kind=%s AND learner_id=%s AND occurrence_id = ANY(%s)''',
            [kind, learner_id, ids])}
    cache = shared.setdefault('__views__', {})
    missing = [value for value in ids if value not in cache]
    if missing:
        for value in missing:
            cache[value] = []
        for row in read(f'''SELECT occurrence_id, learner_kind, learner_id, artifact_id, watched_seconds, duration_seconds, last_heartbeat_at
            FROM {VIEWS_TABLE} WHERE occurrence_id = ANY(%s)''', [missing]):
            cache[row['occurrence_id']].append(row)
    return {
        row['artifact_id']: row
        for value in ids for row in cache[value]
        if row['learner_kind'] == kind and str(row['learner_id']) == str(learner_id)
    }


def fully_watched_occurrences(kind, learner_id, occurrence_ids, *, read=None, hidden=None):
    """Occurrences whose every recording the learner can play was watched to the end."""
    return {key for key, value in recording_completion_evidence(kind, learner_id, occurrence_ids,
                                                                read=read, hidden=hidden).items()
            if value['completed']}


def recording_completion_evidence(kind, learner_id, occurrence_ids, *, read=None, hidden=None):
    """Saved availability and watch evidence; never contact a media provider."""
    read = read or read_rows
    hidden_ids = hidden or hidden_artifact_ids
    from .session_bunny_policy import bunny_recording, recording_uses_bunny
    ids = sorted({str(value) for value in occurrence_ids if value})
    if not ids:
        return {}
    by_occurrence = _recording_rows(ids, read)
    views = _watch_rows(kind, learner_id, ids, read)

    def watched_to_end(artifact_id):
        view = views.get(artifact_id)
        duration = int((view or {}).get('duration_seconds') or 0)
        if duration <= 0:
            return False
        slack = max(FULL_WATCH_SLACK_SECONDS, duration * FULL_WATCH_SLACK_RATIO)
        return int(view['watched_seconds'] or 0) + slack >= duration

    evidence = {}
    for occurrence_id, rows in by_occurrence.items():
        hidden = hidden_ids(rows)
        aliases = {}
        for row in rows:
            if row['artifact_type'] == 'recording' and row['id'] not in hidden:
                aliases.setdefault(_recording_identity(row), []).append(row)
        # Choose the provider before readiness: an Azure alias cannot make a
        # pending Bunny recording playable. Keep watch evidence on either id.
        copies = {}
        for identity, group in aliases.items():
            uses_bunny = any(bunny_recording(row.get('metadata')) or recording_uses_bunny(row, row)
                             for row in group)
            ready = any((bunny_recording(row.get('metadata')).get('state') if uses_bunny
                         else row.get('archive_status')) == 'ready' for row in group)
            if ready:
                copies[identity] = [row['id'] for row in group]
        # Teams can return one recording twice under different ids: watching either copy counts.
        completed = bool(copies) and all(any(watched_to_end(artifact_id) for artifact_id in ids) for ids in copies.values())
        visible_ids = {artifact_id for ids in copies.values() for artifact_id in ids}
        from ...session_results_policy import instant
        available = [instant(row.get('archive_updated_at') or row.get('created_at')) for row in rows
                     if row['id'] in visible_ids]
        finished = [instant(view.get('last_heartbeat_at')) for key, view in views.items()
                    if key in visible_ids and watched_to_end(key)]
        evidence[occurrence_id] = {'ready': bool(copies), 'completed': completed,
            'availableAt': max((value for value in available if value), default=None),
            'completedAt': max((value for value in finished if value), default=None)}
    return evidence


