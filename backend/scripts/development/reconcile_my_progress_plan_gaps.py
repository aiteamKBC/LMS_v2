"""Authorized additions of passive content to existing active learner modules.

Preview by default; bounded transactions, private preimages, rollback rehearsal,
fresh Production revalidation and independent Dev readback. Never writes module
assignments, curriculum, assignment data, progress, hours or signed evidence.
"""
import argparse
import ast
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from apply_completed_hours_correction import connect, dev_writer, digest
from restore_production_plan_coverage import secure_folder
from audit_my_progress_native_inputs import inactive

ALLOWED = {'reading', 'video', 'podcast', 'powerpoint', 'quiz'}
FIELDS = ('id', 'module_catalogue_id', 'week_id', 'type', 'settings_json', 'title', 'expected_otjh')


def save(path, value):
    path.write_text(json.dumps(value, default=str, indent=2), encoding='utf-8')


def definitions(db, ids):
    return {r['component']['id']: r for r in db.execute('''SELECT to_jsonb(c) component,
        to_jsonb(w) week,to_jsonb(m) module FROM curriculum.components c
        LEFT JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
        LEFT JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
        WHERE c.id=ANY(%s)''', [ids])}


def definition_problem(a, b, *, preserve_development_content=False, include_recording_placeholders=False):
    if not a or not b or any(not row.get(key) or inactive(row[key])
                             for row in (a, b) for key in ('component', 'week', 'module')):
        return 'missing_or_retired_parent'
    allowed = ALLOWED | ({'recording_placeholder'} if include_recording_placeholders else set())
    if a['component']['type'] not in allowed or b['component']['type'] not in allowed:
        return 'separate_workflow'
    if b['module'].get('source_type') == 'free_course':
        return 'free_course'
    fields = tuple(key for key in FIELDS if not preserve_development_content
                   or key not in ('settings_json', 'title'))
    if any(a['component'].get(key) != b['component'].get(key) for key in fields):
        return 'definition_changed'
    return None


def plan(db, owners):
    return {
        'modules': db.execute('''SELECT to_jsonb(m) row FROM "Learner".learner_training_plan_modules m
            WHERE learner_id=ANY(%s) ORDER BY id''', [owners]).fetchall(),
        'weeks': db.execute('''SELECT to_jsonb(w) row FROM "Learner".learner_training_plan_weeks w
            JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id
            WHERE m.learner_id=ANY(%s) ORDER BY w.id''', [owners]).fetchall(),
        'components': db.execute('''SELECT to_jsonb(c) row FROM "Learner".learner_training_plan_components c
            JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id
            JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id
            WHERE m.learner_id=ANY(%s) ORDER BY c.id''', [owners]).fetchall(),
    }


def source_ownership(db, uuids, subject_sql):
    return {(r['uuid'], r['module_id']) for r in db.execute('''SELECT DISTINCT owner.uuid::text,
        assigned.module_id FROM (SELECT uuid,enrolment_id FROM ONLY "Learner".learners
        WHERE uuid::text=ANY(%s)) owner CROSS JOIN LATERAL ('''
        + subject_sql.replace('%s', 'owner.enrolment_id') + ''') assigned(module_id,title,current)
        WHERE assigned.current''', [uuids])}


def admission(candidates, source, target, current, owner_map, effective, *, preserve_development_content=False, include_recording_placeholders=False):
    modules = {r['row']['id']: r['row'] for r in current['modules']}
    weeks = {r['row']['id']: r['row'] for r in current['weeks']}
    existing = {(modules[weeks[r['row']['plan_week_id']]['plan_module_id']]['learner_id'],
                 r['row']['curriculum_component_id']) for r in current['components']}
    module_counts = Counter((r['learner_id'], r['curriculum_module_id']) for r in modules.values()
                            if not r.get('retired_at'))
    chosen, held = [], Counter()
    seen = set()
    for row in candidates:
        identity = (row['learner_id'], row['component_id'])
        if identity in seen:
            raise ValueError('Duplicate input activity ownership')
        seen.add(identity)
        module = modules.get(row['module_row'])
        reason = definition_problem(source.get(row['component_id']), target.get(row['component_id']),
                                    preserve_development_content=preserve_development_content,
                                    include_recording_placeholders=include_recording_placeholders)
        if identity in existing:
            reason = 'already_linked_in_existing_or_retired_plan'
        elif owner_map.get(row['learner_id']) != row['uuid']:
            reason = 'owner_mismatch'
        elif (row['uuid'], row['module_id']) not in effective:
            reason = 'not_in_production_plan'
        elif not module or module.get('retired_at') or module['learner_id'] != row['learner_id'] or module['curriculum_module_id'] != row['module_id']:
            reason = 'missing_or_retired_owned_module'
        elif module_counts[(row['learner_id'], row['module_id'])] != 1:
            reason = 'ambiguous_module_assignment'
        elif not reason and any(target[row['component_id']]['component'][key] != row[value]
                                for key, value in (('module_catalogue_id', 'module_id'), ('week_id', 'week_id'))):
            reason = 'placement_changed'
        if reason:
            held[reason] += 1
        else:
            chosen.append(row)
    return chosen, held


def preservation(db, owners):
    result = {}
    for table in ('learners', 'learner_progress_entries', 'learner_monthly_targets',
                  'learner_monthly_signatures', 'manual_month_finalization_events',
                  'learning_reflection_submissions', 'learner_free_courses', 'learner_free_course_progress'):
        field = 'id' if table == 'learners' else 'learner_id'
        only = 'ONLY ' if table == 'learners' else ''
        result[table] = db.execute('SELECT count(*) n,md5(string_agg(md5(to_jsonb(t)::text),\'\' ORDER BY id)) hash '
            'FROM ' + only + '"Learner".' + table + ' t WHERE ' + field + '=ANY(%s)', [owners]).fetchone()
    return result


def verify_plan(before, after, new_weeks, new_components):
    for name, added in (('modules', []), ('weeks', new_weeks), ('components', new_components)):
        ids = {r['id'] for r in added}
        if len(after[name]) != len(before[name]) + len(ids):
            raise RuntimeError('Plan cardinality changed unexpectedly')
        if [r for r in after[name] if r['row']['id'] not in ids] != before[name]:
            raise RuntimeError('Existing plan rows changed')


def insert(db, chosen):
    desired_weeks = list({(r['module_row'], r['week_id']):
                         {k: r[k] for k in ('module_row', 'week_id')} for r in chosen}.values())
    weeks = db.execute('''WITH desired AS (SELECT x.* FROM jsonb_to_recordset(%s) x(module_row bigint,week_id text)
        WHERE NOT EXISTS(SELECT 1 FROM "Learner".learner_training_plan_weeks w
            WHERE w.plan_module_id=x.module_row AND w.curriculum_week_id=x.week_id)),
        numbered AS (SELECT module_row,week_id,row_number() OVER(PARTITION BY module_row ORDER BY week_id)+
            coalesce((SELECT max(position) FROM "Learner".learner_training_plan_weeks w WHERE w.plan_module_id=d.module_row),0) position FROM desired d)
        INSERT INTO "Learner".learner_training_plan_weeks(plan_module_id,curriculum_week_id,position)
        SELECT module_row,week_id,position FROM numbered RETURNING *''', [Jsonb(desired_weeks)]).fetchall()
    payload = [{k: r[k] for k in ('module_row', 'week_id', 'component_id')} for r in chosen]
    components = db.execute('''WITH desired AS (SELECT w.id week_row,x.component_id
        FROM jsonb_to_recordset(%s) x(module_row bigint,week_id text,component_id text)
        JOIN "Learner".learner_training_plan_weeks w ON w.plan_module_id=x.module_row AND w.curriculum_week_id=x.week_id),
        numbered AS (SELECT week_row,component_id,row_number() OVER(PARTITION BY week_row ORDER BY component_id)+
            coalesce((SELECT max(position) FROM "Learner".learner_training_plan_components c WHERE c.plan_week_id=d.week_row),0) position FROM desired d)
        INSERT INTO "Learner".learner_training_plan_components(plan_week_id,curriculum_component_id,position)
        SELECT week_row,component_id,position FROM numbered RETURNING *''', [Jsonb(payload)]).fetchall()
    if len(components) != len(chosen):
        raise RuntimeError('Duplicate or missing week placement')
    return weeks, components


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--inventory', type=Path, required=True)
    parser.add_argument('--batch-size', type=int, default=40)
    parser.add_argument('--preserve-development-content', action='store_true',
                        help='Restore ownership links with Dev content retained; identity, placement, type and hours must still match')
    parser.add_argument('--include-recording-placeholders', action='store_true',
                        help='Include existing recording cards; does not create sessions or change attendance')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rehearse', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 40:
        raise ValueError('Batch size must be 1..40 owners')
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.inventory.resolve().is_relative_to(private):
        raise ValueError('Restricted inventory required')
    candidates = json.loads(args.inventory.read_text(encoding='utf-8'))
    owners = sorted({r['learner_id'] for r in candidates})
    revision = subprocess.check_output(['git', 'rev-parse', 'origin/main'], cwd=ROOT, text=True).strip()
    tree = ast.parse(subprocess.check_output(['git', 'show', revision + ':backend/learner_api/overview_week.py'], cwd=ROOT).decode())
    subject_sql = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == 'HOME_SUBJECTS_SQL' for t in n.targets))
    folder = secure_folder('my-progress-plan-links')
    save(folder / 'inventory.private.json', candidates)
    totals, held = Counter(), Counter()
    for offset in range(0, len(owners), args.batch_size):
        scope = owners[offset:offset + args.batch_size]
        batch = [r for r in candidates if r['learner_id'] in scope]
        refs = sorted({r['component_id'] for r in batch})
        uuids = sorted({r['uuid'] for r in batch})
        prod = connect('production')
        db = dev_writer() if args.apply or args.rehearse else connect('development')
        try:
            source = definitions(prod, refs)
            effective = source_ownership(prod, uuids, subject_sql)
            if args.apply or args.rehearse:
                db.execute("SELECT set_config('application_name','my_progress_plan_links',false)")
                # Wait briefly for the separately owned assignment transaction;
                # never cancel its work or proceed without the ownership lock.
                db.execute("SET LOCAL lock_timeout='90s'")
                db.execute("SET LOCAL statement_timeout='100s'")
                db.execute('''LOCK TABLE "Learner".learner_training_plan_modules,
                    "Learner".learner_training_plan_weeks,"Learner".learner_training_plan_components
                    IN SHARE ROW EXCLUSIVE MODE''')
                db.execute('LOCK TABLE curriculum.modules,curriculum.weeks,curriculum.components IN SHARE MODE')
                db.execute("SET LOCAL statement_timeout='60s'")
                db.execute("SET LOCAL lock_timeout='5s'")
            before = plan(db, scope)
            target = definitions(db, refs)
            owner_map = {r['id']: r['uuid'] for r in db.execute(
                'SELECT id,uuid::text FROM ONLY "Learner".learners WHERE id=ANY(%s)', [scope])}
            chosen, rejected = admission(batch, source, target, before, owner_map, effective,
                                         preserve_development_content=args.preserve_development_content,
                                         include_recording_placeholders=args.include_recording_placeholders)
            held.update(rejected)
            totals['verified_candidates'] += len(chosen)
            if not chosen or not (args.apply or args.rehearse):
                db.rollback()
                continue
            guard = preservation(db, scope)
            prefix = folder / ('batch-' + str(offset))
            save(prefix.with_suffix('.before.private.json'), {'plan': before, 'selected': chosen,
                'source': source, 'target': target, 'preserved': guard, 'revision': revision})
            if args.apply:
                # Rehearse each exact batch under the same ownership locks, then
                # discard its data and notifications before the real insertion.
                db.execute('SAVEPOINT plan_rehearsal')
                trial_weeks, trial_components = insert(db, chosen)
                verify_plan(before, plan(db, scope), trial_weeks, trial_components)
                if preservation(db, scope) != guard:
                    raise RuntimeError('Rehearsal changed unrelated evidence')
                db.execute('ROLLBACK TO SAVEPOINT plan_rehearsal')
                db.execute('RELEASE SAVEPOINT plan_rehearsal')
                if plan(db, scope) != before or preservation(db, scope) != guard:
                    raise RuntimeError('Rehearsal did not restore the original state')
                save(prefix.with_suffix('.savepoint-rehearsed.private.json'), {
                    'discarded_week_rows': len(trial_weeks), 'discarded_activity_rows': len(trial_components),
                    'original_state_verified': True})
            weeks, components = insert(db, chosen)
            after = plan(db, scope)
            verify_plan(before, after, weeks, components)
            if preservation(db, scope) != guard:
                raise RuntimeError('Hours, evidence or unrelated owner state changed')
            fresh = connect('production')
            try:
                if definitions(fresh, refs) != source or source_ownership(fresh, uuids, subject_sql) != effective:
                    raise RuntimeError('Production drift; batch must be recaptured')
            finally:
                fresh.close()
            receipt = {'new_weeks': weeks, 'new_components': components, 'preserved': guard,
                       'after_plan_hash': digest(after), 'owners': scope}
            save(prefix.with_suffix('.validated.private.json'), receipt)
            if args.apply:
                db.commit()
            else:
                db.rollback()
            check = connect('development')
            try:
                if plan(check, scope) != (after if args.apply else before) or preservation(check, scope) != guard:
                    raise RuntimeError('Independent readback differs; inspect batch receipt')
            finally:
                check.close()
            save(prefix.with_suffix('.committed.private.json' if args.apply else '.rehearsed.private.json'), receipt)
            totals['activity_links'] += len(components)
            totals['week_links'] += len(weeks)
            totals['verified_batches'] += 1
            print(json.dumps({'owners_processed': offset + len(scope), 'totals': dict(totals),
                              'committed': args.apply}), flush=True)
        except BaseException as error:
            db.rollback()
            save(folder / 'failure.private.json', {'offset': offset, 'error': type(error).__name__,
                 'message': str(error), 'sqlstate': getattr(error, 'sqlstate', None),
                 'completed_batches': dict(totals)})
            raise
        finally:
            db.close()
            prod.close()
    report = {'totals': dict(totals), 'held': dict(held), 'committed': args.apply,
              'development_content_retained': args.preserve_development_content,
              'rollback_rehearsal': args.rehearse, 'private_receipt': folder.name,
              'total_planned_preserved': True, 'new_module_assignments': 0}
    save(folder / 'summary.json', report)
    print(json.dumps(report))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__,
                          'sqlstate': getattr(error, 'sqlstate', None)}))
        raise SystemExit(1)
