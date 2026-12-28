"""Rehearse seven history-preserving assignment retirements on verified Dev.

Execute only the bounded migration's forward schema step. Existing migration
history and pending ancestors are deliberately neither run nor marked applied.
"""
import argparse
import ast
import importlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
sys.path.insert(0, str(ROOT / 'backend'))
import rehearse_accepted_assignments as base
from restore_assignment_week_links import guard_owners, source_assignment, unchanged, links, TABLE
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb


def preservation(db, owners, ids):
    state = unchanged(db, owners, ids)
    # Compare every existing field even when the nullable column is first added.
    state[TABLE] = db.execute('''SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) h
        FROM (SELECT md5((to_jsonb(t)-'retired_at')::text) h FROM ''' + TABLE +
        ' t WHERE NOT(id=ANY(%s))) x', [ids]).fetchone()
    state['migration_history'] = db.execute("SELECT md5(string_agg(to_jsonb(m)::text,'' ORDER BY id)) h FROM django_migrations m").fetchone()
    return state


def readers(db, rows, *, retired):
    # Execute the real local SQL builders, with no application startup/network.
    from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
    from learner_api.learner_plan_scope import read_scope
    tree = ast.parse((ROOT/'backend/learner_api/overview_week.py').read_text(encoding='utf-8'))
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'component_sql')
    namespace = dict(visible_child_sql=visible_child_sql, visible_week_sql=visible_week_sql)
    exec(compile(ast.Module(body=[function], type_ignores=[]), 'overview_week.component_sql', 'exec'), namespace)
    for row in rows:
        selected = db.execute(namespace['component_sql']("'[]'::jsonb", learner_owned=True),
                              [[row['module_id']], row['enrolment_id']]).fetchall()
        if (row['component'] in {r['id'] for r in selected}) == retired:
            raise RuntimeError('Actual Home SQL retirement result differs')
        with db.cursor(row_factory=tuple_row) as cursor:
            current = read_scope(cursor, row['owner_id'], active_only=True)
            historical = read_scope(cursor, row['owner_id'], active_only=False)
        if (row['component'] in {r[2] for r in current}) == retired:
            raise RuntimeError('Current plan reader differs')
        if row['component'] not in {r[2] for r in historical}:
            raise RuntimeError('Historical plan lost ownership')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    held = json.loads((folder/'extra-links-held.private.json').read_text())
    if len(held) != 7:
        raise RuntimeError('Exactly seven historical assignment cases required')
    p, w = base.connect('production'), base.dev_writer()
    committed = False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:
            raise RuntimeError('Another reconciliation is running')
        # Queue behind the other bounded plan reconciler instead of racing its
        # consecutive batches. Never cancel it or proceed without this lock.
        w.execute("SET LOCAL lock_timeout='60s'")
        w.execute('LOCK TABLE '+TABLE+' IN SHARE ROW EXCLUSIVE MODE')
        w.execute("SET LOCAL lock_timeout='5s'")
        w.execute('LOCK TABLE curriculum.components IN SHARE MODE NOWAIT')
        rows = []
        for case in held:
            if source_assignment(p, case['uuid'], case['component']):
                raise RuntimeError('Production current assignment ownership changed')
            row = w.execute('''SELECT l.id owner_id,l.uuid::text,l.enrolment_id,m.curriculum_module_id module_id,
                pc.curriculum_component_id component,to_jsonb(pc) before
                FROM ONLY "Learner".learners l
                JOIN "Learner".learner_training_plan_modules m ON m.learner_id=l.id
                JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=m.id
                JOIN '''+TABLE+''' pc ON pc.plan_week_id=pw.id
                JOIN curriculum.components c ON c.id=pc.curriculum_component_id
                WHERE pc.id=%s AND l.uuid::text=%s AND c.id=%s AND c.type='assignment'
                  AND m.retired_at IS NULL FOR UPDATE OF pc''',
                [case['plan_component_id'], case['uuid'], case['component']]).fetchone()
            if not row or row['before'].get('retired_at'):
                raise RuntimeError('Canonical retirement candidate changed')
            rows.append(row)
        digest = base.digest(rows)
        if args.apply:
            receipt = json.loads((folder/'component-retirement-rehearsal.json').read_text())
            if receipt.get('status') != 'PASS' or not receipt.get('rollback_verified') or receipt.get('digest') != digest:
                raise RuntimeError('Exact successful rehearsal required')
        ids = [r['before']['id'] for r in rows]
        owners = guard_owners(w, folder, [r['owner_id'] for r in rows])
        before = preservation(w, owners, ids)
        base.save(folder, 'component-retirement-manifest.private.json', rows)
        base.save(folder, 'component-retirement-protected-before.private.json', before)
        migration = importlib.import_module('learner_api.migrations.0050_plan_component_retirement')
        migration.forward(None, SimpleNamespace(connection=SimpleNamespace(vendor='postgresql', cursor=lambda: w.cursor(row_factory=tuple_row))))
        if w.execute('SELECT count(*) n FROM '+TABLE+' WHERE retired_at IS NOT NULL').fetchone()['n']:
            raise RuntimeError('Unexpected prior component retirements')
        readers(w, rows, retired=False)
        print(json.dumps({'stage':'verified_baseline', 'assignments':7}), flush=True)
        for row in rows:
            after = w.execute('UPDATE '+TABLE+' SET retired_at=clock_timestamp() WHERE id=%s RETURNING to_jsonb(learner_training_plan_components) record', [row['before']['id']]).fetchone()['record']
            if {k:v for k,v in after.items() if k!='retired_at'} != {k:v for k,v in row['before'].items() if k!='retired_at'}:
                raise RuntimeError('Canonical assignment relationship changed')
            w.execute('''INSERT INTO "Learner".learner_activity_revisions
                (learner_id,progress_id,report_month,source_system,source_ref,change_kind,before_snapshot,after_snapshot,actor,changed_at)
                VALUES (%s,NULL,NULL,'assignment_parity_restore',%s,'assignment_retired_history_retained',%s,%s,%s,clock_timestamp())''',
                [row['owner_id'],str(row['before']['id']),Jsonb(row['before']),Jsonb(after),folder.name])
        readers(w, rows, retired=True)
        after = preservation(w, owners, ids)
        base.save(folder, 'component-retirement-protected-after.private.json', after)
        if before != after:
            raise RuntimeError('Protected learner/curriculum/history changed')
        postimages = links(w, ids)
        p.rollback()
        p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if any(source_assignment(p,r['uuid'],r['component']) for r in rows):
            raise RuntimeError('Late source ownership drift')
        if args.apply:
            w.commit(); committed = True
        else:
            w.rollback()
        w.close(); w = None
        verify = base.connect('development')
        try:
            expected = postimages if args.apply else {r['before']['id']:r['before'] for r in rows}
            if links(verify,ids) != expected or preservation(verify,owners,ids) != before:
                raise RuntimeError('Independent retirement preservation failed')
            if args.apply:
                readers(verify,rows,retired=True)
        finally:
            verify.close()
        receipt = dict(status='PASS',digest=digest,retired=7,committed=committed,rollback_verified=not args.apply,
            canonical_relationships_preserved=True,current_and_historical_readers_verified=True,
            migration_history='Forward schema step only; pending ancestors neither executed nor marked applied')
        base.save(folder,'component-retirement-commit.json' if args.apply else 'component-retirement-rehearsal.json',receipt)
        print(json.dumps(receipt),flush=True)
    except Exception as exc:
        base.save(folder,'component-retirement-error.private.json',dict(error=type(exc).__name__,detail=str(exc),committed=committed))
        raise
    finally:
        if w is not None:
            w.rollback(); w.close()
        p.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED','error':type(exc).__name__}))
        raise SystemExit(1)
