"""Verified historical aliases; never rewrite a signed payload or progress ID."""
import json


def identity(record):
    """Stable owner-local identity, never title, hours, or numeric ID alone."""
    if record.get('source_system') and record.get('source_activity_id'):
        return {key: record.get(key) or '' for key in (
            'source_system', 'source_activity_id', 'source_attempt_key', 'kind')}
    if not record.get('submitted_at') or not (record.get('component_ref') or record.get('quiz_ref')):
        raise ValueError('Historical progress has no verifiable canonical identity')
    result = {key: str(record.get(key) or '') for key in (
        'kind', 'time_tracking_session_ref', 'submitted_at', 'module_ref',
        'component_ref', 'quiz_ref')}
    if not record.get('time_tracking_session_ref'):
        # Legacy native saves without a session key are direct-ID matches only,
        # additionally verified by timestamp, activity, placement and owner.
        result['id'] = str(record['id'])
    return result


def verified_references(signature, source_owner, target_owner, source_records, target_records):
    """Match every captured progress reference uniquely within the same owner.

    Callers must obtain both graphs from verified source databases. Matching
    identity proves a reference, not equality of historical and current hours.
    """
    if (not source_owner.get('uuid') or str(source_owner['uuid']) != str(target_owner.get('uuid'))
            or signature['learner_id'] != source_owner['id']):
        raise ValueError('Signature owner mismatch')
    capture = json.loads(signature['signature_data'])
    if not signature.get('review_confirmed') or not isinstance(capture.get('rows'), list):
        raise ValueError('Confirmed original capture required')
    result = []
    for original_id in sorted({r['progress_id'] for r in capture['rows'] if r.get('progress_id') is not None}):
        sources = [r for r in source_records if r['id'] == original_id and r['learner_id'] == source_owner['id']]
        if len(sources) != 1:
            raise ValueError('Missing or ambiguous historical progress')
        key = identity(sources[0])
        matches = []
        for record in target_records:
            if record['learner_id'] != target_owner['id'] or record.get('deleted_at'):
                continue
            try:
                if identity(record) == key:
                    matches.append(record)
            except ValueError:
                continue
        if len(matches) != 1:
            raise ValueError('Missing or ambiguous canonical progress')
        result.append({'signature_id': signature['id'], 'original_progress_id': original_id,
            'canonical_progress_id': matches[0]['id'], 'verified_identity': key})
    return result


def resolve(owner, signature_id, original_progress_id, read):
    """Return one owned canonical ID, scoped to the exact immutable signature."""
    rows = read('''SELECT r.canonical_progress_id
        FROM "Learner".monthly_signature_progress_refs r
        JOIN "Learner".learner_monthly_signatures s ON s.id=r.signature_id
        JOIN "Learner".learner_progress_entries p ON p.id=r.canonical_progress_id
          AND p.learner_id=s.learner_id
        WHERE s.id=%s AND s.learner_id=%s AND s.review_confirmed IS TRUE
          AND r.original_progress_id=%s AND p.deleted_at IS NULL''',
        [signature_id, owner['id'], original_progress_id])
    if len(rows) != 1:
        raise ValueError('Historical signature reference unavailable')
    return rows[0]['canonical_progress_id']


def reference_for_row(owner, month, row_id, read):
    """Resolve old activity links, without choosing/merging signers' snapshots."""
    available = read("SELECT to_regclass('\"Learner\".monthly_signature_progress_refs') AS relation", [])
    if not available or not available[0]['relation']:
        return None
    rows = read('''SELECT DISTINCT r.canonical_progress_id
        FROM "Learner".monthly_signature_progress_refs r
        JOIN "Learner".learner_monthly_signatures s ON s.id=r.signature_id
        JOIN "Learner".learner_progress_entries p ON p.id=r.canonical_progress_id
          AND p.learner_id=s.learner_id AND p.deleted_at IS NULL
        CROSS JOIN LATERAL jsonb_array_elements(s.signature_data::jsonb->'rows') captured
        WHERE s.learner_id=%s AND s.report_month=%s AND s.review_confirmed IS TRUE
          AND captured->>'id'=%s AND captured->>'progress_id'=r.original_progress_id::text''',
        [owner['id'], month, str(row_id)])
    ids = {r['canonical_progress_id'] for r in rows}
    return next(iter(ids)) if len(ids) == 1 else None
