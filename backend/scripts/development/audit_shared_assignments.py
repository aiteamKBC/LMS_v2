"""Read-only assignment reconciliation; personal evidence stays in restricted storage.

Uses verified database identities and repeatable-read, read-only transactions.
Never starts Django applications or performs restoration in inventory mode.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import connect
from restore_production_plan_coverage import secure_folder


def save(path, data):
    path.write_text(json.dumps(data, default=str, indent=2), encoding='utf-8')


def collect(environment):
    db = connect(environment)
    try:
        owners = db.execute('''SELECT l.id,l.uuid::text,l.enrolment_id,l.learner_type,
            l.programme_id,l.cohort_id,l.group_id,l.start_date,
            u.uuid::text account_uuid,to_jsonb(u)->>'learner_type' account_kind
            FROM ONLY "Learner".learners l LEFT JOIN enrolment."Created_users" u ON u.id=l.enrolment_id''').fetchall()
        owner_key = 'l.enrolment_id::text=s.learner_id::text' if environment == 'production' else 'l.id=s.learner_id'
        print(json.dumps({'environment': environment, 'stage': 'submission_inventory'}), flush=True)
        submissions = db.execute('''SELECT l.uuid::text,
            (to_jsonb(s)-ARRAY['full_submission','learning_reflection','coach_feedback','evidence_files','quality_check_result'])
            || jsonb_build_object('field_hashes',(SELECT jsonb_object_agg(k,md5(v::text)) FROM jsonb_each(to_jsonb(s)) e(k,v))) record
            FROM "Learner".learning_reflection_submissions s
            LEFT JOIN ONLY "Learner".learners l ON ''' + owner_key + ''' AND l.learner_type=s.learner_kind
            WHERE s.activity_type='assignment' ORDER BY s.submitted_at NULLS FIRST,s.id''').fetchall()
        print(json.dumps({'environment': environment, 'stage': 'progress_inventory'}), flush=True)
        progress = db.execute('''SELECT l.uuid::text,jsonb_build_object('id',p.id,'learner_id',p.learner_id,
            'component_ref',p.component_ref,'kind',p.kind,'accepted',p.accepted,'passed',p.passed,
            'deleted_at',p.deleted_at,'source_system',p.source_system,'source_activity_id',p.source_activity_id,
            'source_attempt_key',p.source_attempt_key,'component_link_source',p.component_link_source) record
            FROM "Learner".learner_progress_entries p
            LEFT JOIN ONLY "Learner".learners l ON l.id=p.learner_id
            WHERE p.kind='assignment' OR p.id IN (SELECT progress_entry_id FROM "Learner".learning_reflection_submissions
                WHERE activity_type='assignment') ORDER BY p.id''').fetchall()
        print(json.dumps({'environment': environment, 'stage': 'plan_inventory'}), flush=True)
        plan = db.execute('''SELECT l.uuid::text,m.id plan_module_id,m.curriculum_module_id module_id,
            w.id plan_week_id,w.curriculum_week_id week_id,c.id plan_component_id,c.curriculum_component_id component_id,
            to_jsonb(c) component_record FROM ONLY "Learner".learners l
            JOIN "Learner".learner_training_plan_modules m ON m.learner_id=l.id
            JOIN "Learner".learner_training_plan_weeks w ON w.plan_module_id=m.id
            JOIN "Learner".learner_training_plan_components c ON c.plan_week_id=w.id
            JOIN curriculum.components definition ON definition.id=c.curriculum_component_id
            WHERE definition.type='assignment' ''').fetchall()
        print(json.dumps({'environment': environment, 'stage': 'catalogue_inventory'}), flush=True)
        catalogue = db.execute("SELECT (to_jsonb(c)-'settings_json') || jsonb_build_object('settings_hash',md5(c.settings_json::text)) record FROM curriculum.components c WHERE c.type='assignment'").fetchall()
        return {'environment': environment, 'captured_at': datetime.now(timezone.utc).isoformat(),
                'owners': owners, 'submissions': submissions, 'progress': progress, 'plan': plan, 'catalogue': catalogue}
    finally:
        db.rollback()
        db.close()


ARCHITECTURE = {'learner_id', 'legacy_enrolment_id', 'enrolment_id', 'learner_name', 'programme_name',
                'plan_component_id', 'monthly_target_id', 'progress_entry_id'}


def compare(production, development):
    populations = [{r['uuid']: r for r in snapshot['owners']} for snapshot in (production, development)]
    if any(len(pop) != len(snapshot['owners']) or None in pop for pop, snapshot in zip(populations, (production, development))):
        raise RuntimeError('Ambiguous learner UUID population')
    common = sorted(populations[0].keys() & populations[1].keys())
    indexes = []
    for snapshot in (production, development):
        index = defaultdict(dict)
        for r in snapshot['submissions']:
            key = r['record']['id']
            if key in index[r['uuid']]:
                raise RuntimeError('Ambiguous submission owner')
            index[r['uuid']][key] = r['record']
        indexes.append(index)
    result = []
    totals = Counter()
    for uuid in common:
        p, d = indexes[0][uuid], indexes[1][uuid]
        differences = []
        for key in sorted(p.keys() | d.keys()):
            a, b = p.get(key), d.get(key)
            changed = sorted(k for k in a['field_hashes'].keys() & b['field_hashes'].keys()
                             if k not in ARCHITECTURE and a['field_hashes'][k] != b['field_hashes'][k]) if a and b else []
            category = 'missing_on_dev' if b is None else 'dev_only' if a is None else 'different_fields' if changed else 'equal_common_fields'
            totals[category] += 1
            if category != 'equal_common_fields':
                differences.append({'id': key, 'category': category, 'fields': changed,
                                    'component': (a or b).get('component_ref') or (a or b).get('activity_id')})
        result.append({'uuid': uuid, 'reference': hashlib.sha256(uuid.encode()).hexdigest()[:12],
                       'production_owner': populations[0][uuid], 'development_owner': populations[1][uuid],
                       'production_submissions': len(p), 'development_submissions': len(d),
                       'differences': differences, 'after': 'unchanged', 'acceptance': 'UNVERIFIED'})
    return result, {'shared_learners': len(common), 'submission_comparison': dict(totals),
                    'learners_with_submission_differences': sum(bool(r['differences']) for r in result),
                    'production_unmatched_submission_owners': sum(r['uuid'] is None for r in production['submissions']),
                    'development_unmatched_submission_owners': sum(r['uuid'] is None for r in development['submissions']),
                    'database_writes': False, 'acceptance': 'UNVERIFIED: identity, lineage, runtime and attachment checks pending'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--folder', type=Path)
    args = parser.parse_args()
    folder = args.folder or secure_folder('shared-assignment-parity')
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not folder.resolve().is_relative_to(private) or not folder.is_dir():
        raise RuntimeError('Restricted evidence folder required')
    snapshots = []
    for env in ('production', 'development'):
        snapshot = collect(env)
        save(folder / (env + '-inventory.private.json'), snapshot)
        snapshots.append(snapshot)
        print(json.dumps({'environment': env, 'owners': len(snapshot['owners']), 'read_only': True}), flush=True)
    learners, summary = compare(*snapshots)
    save(folder / 'learners.private.json', learners)
    save(folder / 'summary.json', summary)
    print(json.dumps({**summary, 'folder': str(folder)}), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'error': type(error).__name__, 'sqlstate': getattr(error, 'sqlstate', None)}))
        raise SystemExit(1)
