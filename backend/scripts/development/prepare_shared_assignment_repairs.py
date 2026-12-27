"""Plan source-proven missing assignment repairs without database writes."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import rehearse_accepted_assignments as base
from rehearse_merged_assignments import authorization
from restore_submission_feedback import read as read_submissions


def draft(p, d, candidate, *, allow_update=False, preserve_source_evidence=False):
    source = read_submissions(p, [candidate['id']], True)[candidate['id']]
    s = source['row']
    if s['status'] != 'draft' or s['progress_entry_id'] is not None or s['reviewed_at'] or s['reviewed_by']:
        raise RuntimeError('Draft source has changed or has progress/review dependencies')
    owner = base.owners(d)[source['uuid']]
    identity = d.execute('''SELECT l.learner_type,l.uuid::text,u.uuid::text account_uuid
        FROM ONLY "Learner".learners l JOIN enrolment."Created_users" u ON u.id=l.enrolment_id
        WHERE l.id=%s''', [owner['id']]).fetchone()
    if not identity or identity['uuid'] != identity['account_uuid'] or identity['learner_type'] != s['learner_kind']:
        raise RuntimeError('Unverified canonical enrolment relationship')
    plans = base.owned_plan(d, owner['id'], candidate['component'])
    if len(plans) != 1 or plans[0]['retired_at'] or plans[0]['status'] == 'inactive':
        raise RuntimeError('Missing or inactive unique owned plan')
    plan = plans[0]
    if plan['module_id'] != plan['authored_module']:
        raise RuntimeError('Component belongs to a different module')
    definition = p.execute('SELECT id,type,title,week_id,module_catalogue_id FROM curriculum.components WHERE id=%s', [candidate['component']]).fetchone()
    if definition != {'id': plan['component_id'], 'type': plan['type'], 'title': plan['title'],
                       'week_id': plan['authored_week'], 'module_catalogue_id': plan['authored_module']}:
        raise RuntimeError('Different curriculum definition')
    placement = d.execute('''SELECT m.status module_status,w.status week_status,aw.status authored_status
        FROM curriculum.modules m JOIN curriculum.weeks w ON w.module_catalogue_id=m.module_catalogue_id
        JOIN curriculum.weeks aw ON aw.module_catalogue_id=m.module_catalogue_id
        WHERE m.module_catalogue_id=%s AND w.id=%s AND aw.id=%s''',
        [plan['module_id'], plan['week_id'], plan['authored_week']]).fetchone()
    if not placement or any(str(v or '').strip().lower() == 'inactive' for v in placement.values()):
        raise RuntimeError('Inactive curriculum placement')
    duplicates = d.execute('''SELECT id FROM "Learner".learning_reflection_submissions
        WHERE id::text=%s OR (learner_id=%s AND activity_type='assignment'
        AND coalesce(nullif(component_ref,''),activity_id)=%s AND assignment_topic_id=%s)''',
        [s['id'], owner['id'], candidate['component'], s['assignment_topic_id']]).fetchall()
    old = None
    if allow_update:
        existing = read_submissions(d, [s['id']]).get(s['id'])
        if not existing or existing['uuid'] != source['uuid']:
            raise RuntimeError('Existing draft ownership differs')
        old = existing['row']
        if old['status'] != 'draft' or old['progress_entry_id'] is not None or old['submitted_at'] >= s['submitted_at']:
            raise RuntimeError('Target is not an older unlinked draft')
        if {str(r['id']) for r in duplicates} != {s['id']}:
            raise RuntimeError('Draft business key is ambiguous')
        if old['plan_component_id'] not in (None, plan['plan_component_id']):
            raise RuntimeError('Existing canonical plan link differs')
        excluded = {'learner_id','learner_name','programme_name','_context'}
        history = p.execute('''SELECT snapshot FROM curriculum.record_revisions
            WHERE entity_type='assignment_submission' AND entity_id=%s''', [s['id']]).fetchall()
        if not any(len(r['snapshot'].keys() & old.keys() - excluded) >= 15
                   and all(r['snapshot'][k] == old[k] for k in r['snapshot'].keys() & old.keys() - excluded) for r in history):
            raise RuntimeError('Older Dev draft is not represented in Production revision history')
    elif duplicates:
        raise RuntimeError('Submission ID or business key already exists')
    # Restore no dangling file references. Existing metadata must resolve to
    # the same owner, activity, blob and exact recorded file attributes.
    attachments = []
    evidence_catalogue = None
    if preserve_source_evidence:
        from preserve_assignment_evidence_catalogue import prepare as prepare_evidence
        attachments, evidence_catalogue = prepare_evidence(p, d, s, source['uuid'], owner,
                                                          base.columns(d, '"Learner".evidence_files'))
    for filename in (() if preserve_source_evidence else s['evidence_files'] or []):
        if not isinstance(filename, str):
            raise RuntimeError('Unsupported attachment representation')
        files = p.execute('''SELECT e.id::text,e.blob_name,e.original_filename,e.size_bytes,e.content_type
            FROM "Learner".evidence_files e JOIN ONLY "Learner".learners l
              ON l.enrolment_id::text=e.learner_id::text AND l.learner_type=e.learner_kind
            WHERE l.uuid::text=%s AND e.original_filename=%s AND (e.component_ref=%s OR e.section_ref=%s)''',
            [source['uuid'], filename, s['component_ref'], s['activity_id']]).fetchall()
        if len(files) != 1:
            raise RuntimeError('Attachment source identity unresolved')
        f = files[0]
        target = d.execute('''SELECT id::text,blob_name,original_filename,size_bytes,content_type,learner_profile_id
            FROM "Learner".evidence_files WHERE id::text=%s''', [f['id']]).fetchone()
        if target is None:
            original = p.execute('SELECT to_jsonb(e) record FROM "Learner".evidence_files e WHERE id::text=%s', [f['id']]).fetchone()['record']
            if original['progress_entry_id'] is not None or original['status'] != 'approved' or original['container'] != 'evidence-approved':
                raise RuntimeError('Missing draft evidence has an unverified lifecycle')
            if d.execute('SELECT id FROM "Learner".evidence_files WHERE blob_name=%s', [f['blob_name']]).fetchall():
                raise RuntimeError('Draft evidence blob already belongs to another identity')
            evidence_columns = base.columns(d, '"Learner".evidence_files')
            restored = {k:v for k,v in original.items() if k in evidence_columns}
            restored.update(learner_profile_id=owner['id'],plan_component_id=plan['plan_component_id'],progress_entry_id=None)
            attachments.append({'source': {**f, 'record': original}, 'insert': restored})
            continue
        if target['learner_profile_id'] != owner['id'] or any(target[k] != f[k] for k in f):
            raise RuntimeError('Attachment metadata needs separate restoration')
        attachments.append({'source': f, 'insert': None})
    columns = base.columns(d, base.SUBMISSIONS)
    target = {**(old or {}), **{k: v for k, v in s.items() if k in columns}}
    target.update(learner_id=owner['id'], legacy_enrolment_id=str(owner['enrolment_id']),
                  plan_component_id=plan['plan_component_id'], progress_entry_id=None,
                  monthly_target_id=None, quiz_id=None)
    if old and (old['monthly_target_id'] is not None or old['quiz_id'] is not None):
        raise RuntimeError('Existing draft has additional canonical relationships')
    result = {'source_submission': source, 'owner': owner, 'plan': plan, 'submission': target,
            'before_submission': existing if old else None, 'progress': None, 'ksbs': [], 'attachments': attachments,
            'month': datetime.fromisoformat(s['submitted_at']).astimezone(ZoneInfo('Europe/London')).strftime('%Y-%m'),
            'operation': 'update_older_draft' if old else 'restore_missing_draft'}
    if preserve_source_evidence:
        result['source_evidence_catalogue'] = evidence_catalogue
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--existing', action='store_true', help='Plan verified older drafts with full preimages')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    if args.existing:
        data = json.loads((folder / 'content-conflicts.private.json').read_text())
        candidates = []
        for sid, value in data['production'].items():
            s = value['row']; old = data['development'][sid]['row']
            candidates.append({'id': sid, 'uuid': value['uuid'], 'component': s['component_ref'] or s['activity_id'],
                'status': s['status'], 'progress_entry_id': s['progress_entry_id'],
                'category': 'unique_owned_candidate' if old['progress_entry_id'] is None else 'existing_progress_requires_attempt_review'})
    else:
        candidates = json.loads((folder / 'missing-classification.private.json').read_text())
    _, protected = authorization()
    held_ids = {sid for r in protected for sid in r['source_ids']}
    prepared, held = [], []
    p, d = base.connect('production'), base.connect('development')
    try:
        for index, candidate in enumerate(candidates):
            p.execute('SAVEPOINT source_candidate'); d.execute('SAVEPOINT target_candidate')
            try:
                if candidate['id'] in held_ids:
                    raise RuntimeError('Explicit prior hold')
                if candidate['category'] != 'unique_owned_candidate':
                    raise RuntimeError(candidate['category'])
                if candidate['status'] == 'draft':
                    prepared.append(draft(p, d, candidate, allow_update=args.existing))
                else:
                    bundle = base.source_bundle(p, [candidate['progress_entry_id']], expected_ksbs=None)
                    rows, _ = base.prepare(p, d, bundle, allow_owned_assignment_week_move=True)
                    if len(rows) != 1 or (rows[0]['before_submission'] is not None) != args.existing:
                        raise RuntimeError('Missing submission scope changed')
                    r = rows[0]
                    if d.execute('''SELECT EXISTS(SELECT 1 FROM "Learner".learner_monthly_signatures
                        WHERE learner_id=%s AND report_month=%s) OR EXISTS(SELECT 1 FROM "Learner".manual_month_finalization_events
                        WHERE learner_id=%s AND report_month=%s) protected''',
                        [r['owner']['id'], r['month'], r['owner']['id'], r['month']]).fetchone()['protected']:
                        raise RuntimeError('Signed or finalized month requires separate review')
                    rows[0]['operation'] = 'restore_progress_update_submission' if args.existing else 'restore_missing_progress_and_submission'
                    rows[0]['source_bundle'] = bundle
                    prepared.extend(rows)
            except Exception as error:
                p.execute('ROLLBACK TO SAVEPOINT source_candidate'); d.execute('ROLLBACK TO SAVEPOINT target_candidate')
                held.append({**candidate, 'reason': str(error), 'error': type(error).__name__})
            finally:
                p.execute('RELEASE SAVEPOINT source_candidate'); d.execute('RELEASE SAVEPOINT target_candidate')
            if (index + 1) % 10 == 0:
                print(json.dumps({'processed': index + 1, 'prepared': len(prepared), 'held': len(held)}), flush=True)
        base.save(folder, 'repair-manifest.private.json', prepared)
        base.save(folder, 'repair-held.private.json', held)
        summary = {'prepared': len(prepared), 'operations': dict(Counter(r['operation'] for r in prepared)),
                   'held': len(held), 'reasons': dict(Counter(r['reason'] for r in held)), 'database_writes': False}
        base.save(folder, 'repair-plan-summary.json', summary)
        print(json.dumps(summary), flush=True)
    finally:
        p.close(); d.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'error': type(error).__name__}), flush=True)
        raise SystemExit(1)
