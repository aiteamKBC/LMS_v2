"""Read-only, bounded inventory of missing content in existing active plans.

Does not create/restore modules or write assignment data. Private candidates
are diagnostic evidence only and require fresh parent/ownership validation.
"""
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from learner_effective_plan_parity import collect
from restore_production_plan_coverage import build_candidates, connect, secure_folder


def main():
    folder = secure_folder('my-progress-plan-gaps')
    production = collect('production', include_hierarchy=False, effective_batch_size=20)
    development = collect('development', include_hierarchy=False)
    (folder / 'catalogues.private.json').write_text(json.dumps(
        {'production': production, 'development': development}, default=str), encoding='utf-8')
    source_owners = {r['uuid'] for r in production['owners']}
    owners = [r['id'] for r in development['owners'] if r['uuid'] in source_owners]
    definitions = {r['id']: r for r in development['catalogue']}
    candidates, held = [], Counter()
    db = connect('development')
    try:
        for offset in range(0, len(owners), 20):
            grouped = db.execute('''SELECT l.uuid::text,l.id learner_id,m.id module_row,
                m.curriculum_module_id module_id,w.id week_row,w.curriculum_week_id week_id,
                w.position week_position,
                jsonb_agg(jsonb_build_array(c.id,c.curriculum_component_id,c.position)) components
                FROM ONLY "Learner".learners l
                JOIN "Learner".learner_training_plan_modules m ON m.learner_id=l.id AND m.retired_at IS NULL
                LEFT JOIN "Learner".learner_training_plan_weeks w ON w.plan_module_id=m.id
                LEFT JOIN "Learner".learner_training_plan_components c ON c.plan_week_id=w.id
                WHERE l.id=ANY(%s)
                GROUP BY l.uuid,l.id,m.id,m.curriculum_module_id,w.id,w.curriculum_week_id,w.position''',
                [owners[offset:offset + 20]]).fetchall()
            plan = [{**{k: v for k, v in row.items() if k != 'components'},
                     'component_row': part[0], 'component_id': part[1], 'component_position': part[2]}
                    for row in grouped for part in row['components']]
            proposed, rejected = build_candidates(production, development, plan)
            held.update(rejected)
            for row in proposed:
                if definitions[row['component_id']]['type'] in ('assignment', 'live_session'):
                    held['separate_workflow'] += 1
                else:
                    candidates.append(row)
            print(json.dumps({'owners_checked': min(offset + 20, len(owners)),
                              'candidates': len(candidates)}), flush=True)
        (folder / 'candidates.private.json').write_text(json.dumps(candidates), encoding='utf-8')
        report = {'shared_learners': len(owners), 'candidate_components': len(candidates),
                  'candidate_learners': len({r['uuid'] for r in candidates}),
                  'held': dict(held), 'database_writes': False, 'private_inventory': folder.name}
        (folder / 'summary.json').write_text(json.dumps(report), encoding='utf-8')
        print(json.dumps(report))
    finally:
        db.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__,
                          'sqlstate': getattr(error, 'sqlstate', None)}))
        raise SystemExit(1)
