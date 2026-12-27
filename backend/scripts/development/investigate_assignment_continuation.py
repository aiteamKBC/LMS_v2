"""Collect scoped, read-only lineage evidence. Private records stay outside Git."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import connect
from restore_submission_feedback import read


def save(folder, name, value):
    (folder / name).write_text(json.dumps(value, default=str), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('baseline', type=Path)
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not all(p.resolve().is_relative_to(private) for p in (args.folder, args.baseline)):
        raise RuntimeError('Restricted evidence paths required')
    population = json.loads((args.folder / 'learners.private.json').read_text())
    before = json.loads((args.baseline / 'per-learner-reconciliation.private.json').read_text())
    components = sorted({c for row in before for key in ('production_only_components', 'development_only_components')
                         for c in row['after'].get('projection_comparison', {}).get(key, [])})
    submission_ids = sorted({diff['id'] for row in population for diff in row['differences']})
    uuids = [row['uuid'] for row in population]
    for env in ('production', 'development'):
        db = connect(env)
        try:
            data = {'submissions': read(db, submission_ids, production=env == 'production')}
            data['components'] = db.execute('SELECT to_jsonb(c) record FROM curriculum.components c WHERE id=ANY(%s)', [components]).fetchall()
            module_ids = sorted({r['record']['module_catalogue_id'] for r in data['components'] if r['record'].get('module_catalogue_id')})
            week_ids = sorted({r['record']['week_id'] for r in data['components'] if r['record'].get('week_id')})
            # Source catalogue supplies identities even when Dev lacks the row.
            if env == 'development':
                source = json.loads((args.folder / 'production-lineage.private.json').read_text())
                module_ids = sorted(set(module_ids) | {r['record']['module_catalogue_id'] for r in source['components'] if r['record'].get('module_catalogue_id')})
                week_ids = sorted(set(week_ids) | {r['record']['week_id'] for r in source['components'] if r['record'].get('week_id')})
            data['modules'] = db.execute('SELECT to_jsonb(m) record FROM curriculum.modules m WHERE module_catalogue_id=ANY(%s)', [module_ids]).fetchall()
            data['weeks'] = db.execute('SELECT to_jsonb(w) record FROM curriculum.weeks w WHERE id=ANY(%s)', [week_ids]).fetchall()
            data['plans'] = db.execute('''SELECT l.uuid::text,to_jsonb(m) module_record,to_jsonb(w) week_record,to_jsonb(c) component_record
                FROM ONLY "Learner".learners l JOIN "Learner".learner_training_plan_modules m ON m.learner_id=l.id
                LEFT JOIN "Learner".learner_training_plan_weeks w ON w.plan_module_id=m.id
                LEFT JOIN "Learner".learner_training_plan_components c ON c.plan_week_id=w.id
                WHERE l.uuid::text=ANY(%s) AND m.curriculum_module_id=ANY(%s)''', [uuids, module_ids]).fetchall()
            data['revisions'] = db.execute('''SELECT to_jsonb(r) record FROM curriculum.record_revisions r
                WHERE entity_id=ANY(%s) ORDER BY created_at,id''', [components + module_ids + week_ids + submission_ids]).fetchall()
            evidence_owner = 'l.enrolment_id::text=e.learner_id::text' if env == 'production' else 'l.id=e.learner_profile_id'
            data['evidence'] = db.execute('''SELECT l.uuid::text,to_jsonb(e) record FROM "Learner".evidence_files e
                JOIN ONLY "Learner".learners l ON ''' + evidence_owner + ''' AND l.learner_type=e.learner_kind
                WHERE l.uuid::text=ANY(%s)''', [uuids]).fetchall()
            data['history_tables'] = db.execute("SELECT table_schema,table_name FROM information_schema.tables WHERE table_schema IN ('Learner','curriculum') AND (table_name LIKE '%attempt%' OR table_name LIKE '%submission%history%' OR table_name LIKE '%audit%')").fetchall()
            save(args.folder, env + '-lineage.private.json', data)
            print(json.dumps({'environment': env, 'read_only': True, 'components': len(data['components']),
                              'revisions': len(data['revisions']), 'submission_cases': len(data['submissions'])}), flush=True)
        finally:
            db.rollback()
            db.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'status': 'BLOCKED', 'error': type(exc).__name__, 'sqlstate': getattr(exc, 'sqlstate', None)}))
        raise SystemExit(1)
