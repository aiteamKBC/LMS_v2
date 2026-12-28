"""Prove a later source attempt without discarding the older accepted ledger."""
from datetime import datetime


def validate_history(source, target):
    a, b = source['row'], target['row']
    if source['uuid'] != target['uuid'] or a['id'] != b['id']:
        raise RuntimeError('Attempt owner or submission identity differs')
    if b['status'] != 'accepted' or not b['progress_entry_id'] or a['status'] not in ('accepted', 'draft'):
        raise RuntimeError('Expected accepted earlier attempt and later accepted/draft attempt')
    for field in ('activity_type', 'activity_id', 'component_ref', 'assignment_topic_id', 'learner_kind'):
        if a[field] != b[field]:
            raise RuntimeError('Attempt business identity differs')
    if a['activity_type'] != 'assignment' or datetime.fromisoformat(a['submitted_at']) <= datetime.fromisoformat(b['submitted_at']):
        raise RuntimeError('Source is not a later assignment attempt')
    old_content = {k:v for k,v in b['full_submission'].items() if k != 'assignmentAttemptHistory'}
    candidates = [h for h in a['full_submission'].get('assignmentAttemptHistory', [])
        if h.get('content') == old_content and h.get('submittedAt')
        and datetime.fromisoformat(h['submittedAt']) == datetime.fromisoformat(b['submitted_at'])]
    if len(candidates) != 1:
        raise RuntimeError('Earlier complete submission is not uniquely represented in source history')
    h = candidates[0]
    if h['status'] != 'rejected' or not h.get('reviewedAt') or not b.get('reviewed_at'):
        raise RuntimeError('Expected later rejection of the earlier attempt')
    if datetime.fromisoformat(h['reviewedAt']) <= datetime.fromisoformat(b['reviewed_at']):
        raise RuntimeError('Earlier Dev verdict is newer than source history')
    if a['status'] == 'accepted':
        if not a['progress_entry_id'] or not a['reviewed_at'] or datetime.fromisoformat(a['reviewed_at']) <= datetime.fromisoformat(h['reviewedAt']):
            raise RuntimeError('Latest accepted attempt has no later review/ledger')
    elif any(a.get(k) for k in ('progress_entry_id', 'reviewed_at', 'reviewed_by')):
        raise RuntimeError('Latest draft unexpectedly has a review or ledger')
    return h


def verify_ledgers(p, d, source, target):
    history = validate_history(source, target)
    old = d.execute('''SELECT to_jsonb(p) record,l.uuid::text FROM "Learner".learner_progress_entries p
        JOIN ONLY "Learner".learners l ON l.id=p.learner_id WHERE p.id=%s''', [target['row']['progress_entry_id']]).fetchone()
    if not old or old['uuid'] != source['uuid'] or not old['record']['accepted'] or old['record']['deleted_at']:
        raise RuntimeError('Earlier canonical accepted ledger changed')
    candidates = p.execute('''SELECT to_jsonb(p) record FROM "Learner".learner_progress_entries p
        JOIN ONLY "Learner".learners l ON l.id=p.learner_id
        WHERE l.uuid::text=%s AND p.component_ref=%s AND p.component_type='assignment' ''',
        [source['uuid'], source['row']['component_ref']]).fetchall()
    fields = ('accepted','component_ref','kind','attempt','time_taken','actual_seconds','reported_time',
        'submitted_at','reporting_month','started_at','verified_seconds','feedback','grade','points',
        'expected_otjh','claimed_seconds','passed','deleted_at','component_type','time_tracking_source')
    matches = [r['record'] for r in candidates if all(r['record'].get(k) == old['record'].get(k) for k in fields)]
    if len(matches) != 1 or matches[0]['id'] == source['row']['progress_entry_id']:
        raise RuntimeError('Earlier ledger has no unique distinct source attempt')
    return dict(history=history, source_previous_progress=matches[0], target_previous_progress=old['record'])
