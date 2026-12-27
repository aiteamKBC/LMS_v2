"""Fresh read-only native completion inventory for shared learner UUIDs.

Never recreates curricula. Only existing active, learner-owned components can
be candidates. Representation checks include previous restoration receipts.
"""
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'backend/scripts/development'))
import sync_shared_native_progress as sync


def inactive(row):
    return any(row.get(key) not in (None, False, '', 0, 'false')
               for key in ('deleted_at', 'deleted_via_parent', 'is_deleted', 'is_archived')) or str(
                   row.get('status') or '').lower().strip() in {'inactive', 'archived', 'deleted'}


def main():
    p, d = sync.recovery.connect('production'), sync.recovery.connect('development')
    try:
        owners = sync.recovery.owners(d)
        candidates = p.execute('''SELECT l.uuid::text, jsonb_build_object(
            'id',p.id,'kind',p.kind,'component_ref',p.component_ref,'quiz_ref',p.quiz_ref,
            'submitted_at',p.submitted_at,'time_tracking_session_ref',p.time_tracking_session_ref) record
            FROM "Learner".learner_progress_entries p
            JOIN ONLY "Learner".learners l ON l.id=p.learner_id
            WHERE l.uuid::text=ANY(%s) AND coalesce(p.source_system,'')=''
            AND p.deleted_at IS NULL AND p.kind IN ('component','video','quiz','quiz_reading')
            ORDER BY l.id,p.id''', [list(owners)]).fetchall()
        print(json.dumps({'source_native_records': len(candidates), 'stage': 'checking_representation'}), flush=True)
        remaining = sync.available(d, candidates, owners)
        print(json.dumps({'unrepresented_records': len(remaining), 'stage': 'checking_existing_parents'}), flush=True)
        full = list(sync.recovery.snapshot(p, [r['record']['id'] for r in remaining]).values())
        refs = list({r['record']['component_ref'] for r in full if r['record']['component_ref']})
        definitions = {r['id']: r for r in d.execute('''SELECT c.id,c.module_catalogue_id,
            to_jsonb(c) component,to_jsonb(w) week,to_jsonb(m) module,
            to_jsonb(c)->>'deleted_at' deleted_at
            FROM curriculum.components c
            LEFT JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
            LEFT JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
            WHERE c.id=ANY(%s)''', [refs])}
        ownership = {(r['learner_id'], r['component_id']) for r in d.execute('''
            SELECT m.learner_id,c.curriculum_component_id component_id
            FROM "Learner".learner_training_plan_modules m
            JOIN "Learner".learner_training_plan_weeks w ON w.plan_module_id=m.id
            JOIN "Learner".learner_training_plan_components c ON c.plan_week_id=w.id
            WHERE m.retired_at IS NULL AND c.curriculum_component_id=ANY(%s)''', [refs])}
        admitted, held = [], []
        for item in full:
            r = item['record']
            owner = owners[item['uuid']]
            definition = definitions.get(r['component_ref'])
            reason = sync.recovery.input_problem(r, owner, definition)
            if reason is None and (not definition['week'] or not definition['module']
                                   or any(inactive(definition[k]) for k in ('component', 'week', 'module'))):
                reason = 'inactive_or_missing_parent'
            if reason is None and (owner['id'], r['component_ref']) not in ownership:
                reason = 'not_in_existing_active_learner_plan'
            if reason is None:
                admitted.append(item)
            else:
                held.append({**item, 'reason': reason})
        folder = sync.recovery.secure_folder('my-progress-native-inventory')
        (folder / 'candidates.private.json').write_text(json.dumps(admitted), encoding='utf-8')
        (folder / 'held.private.json').write_text(json.dumps(held), encoding='utf-8')
        report = {'source_native_records': len(candidates), 'unrepresented_records': len(full),
                  'eligible_existing_plan_inputs': len(admitted),
                  'eligible_learners': len({r['uuid'] for r in admitted}),
                  'held': dict(Counter(r['reason'] for r in held)),
                  'database_writes': False, 'private_inventory': folder.name}
        (folder / 'summary.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report), flush=True)
    finally:
        p.rollback()
        p.close()
        d.rollback()
        d.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        import traceback
        print(json.dumps({'status': 'blocked', 'error_type': type(error).__name__,
            'sqlstate': getattr(error, 'sqlstate', None), 'frames': [
                {'file': Path(f.filename).name, 'line': f.lineno}
                for f in traceback.extract_tb(error.__traceback__)[-4:]]}))
        raise SystemExit(1)
