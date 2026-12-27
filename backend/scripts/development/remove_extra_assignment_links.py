"""Remove only approved, unreferenced Dev assignment ownership links."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import rehearse_accepted_assignments as base
from restore_assignment_week_links import source_assignment, guard_owners, unchanged, links, TABLE
from psycopg import sql
from psycopg.types.json import Jsonb


def prepare(p, d, cases):
    references = d.execute("SELECT table_schema,table_name FROM information_schema.columns WHERE column_name='plan_component_id' AND table_schema NOT IN ('information_schema','pg_catalog')").fetchall()
    rows, held = [], []
    for case in cases:
        if source_assignment(p, case['uuid'], case['component']):
            raise RuntimeError('Production Home now owns this assignment')
        owned = d.execute('''SELECT l.id owner_id,l.uuid::text,to_jsonb(pc) before
            FROM ONLY "Learner".learners l JOIN "Learner".learner_training_plan_modules m ON m.learner_id=l.id
            JOIN "Learner".learner_training_plan_weeks w ON w.plan_module_id=m.id
            JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=w.id
            WHERE l.uuid::text=%s AND pc.curriculum_component_id=%s''', [case['uuid'],case['component']]).fetchall()
        if len(owned) != 1:
            raise RuntimeError('Expected extra link is ambiguous or changed')
        row = owned[0]
        dependencies = []
        for table in references:
            count = d.execute(sql.SQL('SELECT count(*) n FROM {} WHERE plan_component_id=%s').format(sql.Identifier(table['table_schema'],table['table_name'])), [row['before']['id']]).fetchone()['n']
            if count:
                dependencies.append({**table,'count':count})
        if dependencies:
            held.append({**case, 'plan_component_id':row['before']['id'], 'dependencies':dependencies,
                         'reason':'Canonical submission/progress/evidence relationships must be retained'})
        else:
            rows.append({**row, 'component':case['component']})
    if len(rows) != 22 or len(held) != 7:
        raise RuntimeError('Verified removable/history-linked scope changed')
    return rows, held


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence path required')
    ledger = json.loads((folder/'availability-cases.private.json').read_text())
    cases = [{'uuid':r['uuid'],'component':c['component']} for r in ledger for c in r['cases'] if c['visible_only_in']=='development']
    p, w = base.connect('production'), base.dev_writer()
    committed = False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:
            raise RuntimeError('Another reconciliation is running')
        w.execute('LOCK TABLE '+TABLE+' IN SHARE ROW EXCLUSIVE MODE')
        w.execute('LOCK TABLE curriculum.components IN SHARE MODE NOWAIT')
        rows, held = prepare(p,w,cases)
        ids = [r['before']['id'] for r in rows]
        w.execute('SELECT id FROM '+TABLE+' WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [ids]).fetchall()
        if prepare(p,w,cases) != (rows,held):
            raise RuntimeError('Dependencies changed while locking')
        digest = base.digest(rows)
        if args.apply:
            receipt = json.loads((folder/'extra-links-rehearsal.json').read_text())
            if receipt.get('status')!='PASS' or not receipt.get('rollback_verified') or receipt.get('digest')!=digest:
                raise RuntimeError('Exact successful rehearsal required')
        owners = guard_owners(w,folder,[r['owner_id'] for r in rows])
        before = unchanged(w,owners,ids)
        base.save(folder,'extra-links-manifest.private.json',rows)
        base.save(folder,'extra-links-held.private.json',held)
        base.save(folder,'extra-links-protected-before.private.json',before)
        print(json.dumps({'stage':'verified_baseline','removable':len(rows),'held_with_history':len(held)}),flush=True)
        for row in rows:
            w.execute('DELETE FROM '+TABLE+' WHERE id=%s', [row['before']['id']])
            w.execute('''INSERT INTO "Learner".learner_activity_revisions
                (learner_id,progress_id,report_month,source_system,source_ref,change_kind,before_snapshot,after_snapshot,actor,changed_at)
                VALUES (%s,NULL,NULL,'assignment_parity_restore',%s,'unreferenced_assignment_link_removed',%s,'{}'::jsonb,%s,clock_timestamp())''',
                [row['owner_id'],str(row['before']['id']),Jsonb(row['before']),folder.name])
        after = unchanged(w,owners,ids)
        base.save(folder,'extra-links-protected-after.private.json',after)
        if links(w,ids) or after!=before:
            raise RuntimeError('Removal affected protected data')
        p.rollback()
        p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if any(source_assignment(p,r['uuid'],r['component']) for r in rows):
            raise RuntimeError('Late source ownership drift')
        if args.apply:
            w.commit()
            committed=True
        else:
            w.rollback()
        w.close()
        w=None
        verify=base.connect('development')
        try:
            expected={} if args.apply else {r['before']['id']:r['before'] for r in rows}
            if links(verify,ids)!=expected or unchanged(verify,owners,ids)!=before:
                raise RuntimeError('Independent removal readback/preservation failed')
        finally:
            verify.close()
        receipt={'status':'PASS','digest':digest,'removed':len(rows),'held':len(held),'committed':committed,
                 'rollback_verified':not args.apply,'learner_data_and_canonical_history_unchanged':True}
        base.save(folder,'extra-links-commit.json' if args.apply else 'extra-links-rehearsal.json',receipt)
        print(json.dumps(receipt),flush=True)
    except Exception as exc:
        base.save(folder,'extra-links-error.private.json',{'error':type(exc).__name__,'detail':str(exc),'committed':committed})
        raise
    finally:
        if w is not None:w.rollback();w.close()
        p.close()


if __name__=='__main__':
    try:main()
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED','error':type(exc).__name__}))
        raise SystemExit(1)
