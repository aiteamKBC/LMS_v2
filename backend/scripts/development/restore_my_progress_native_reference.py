"""Exact native reading reference repair; private reviewed plan, rehearsal first.

Only restores a missing attempt or original placement on an existing attempt.
Never rewrites recorded time, documents, plan membership or assignment data.
"""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
from psycopg.types.json import Jsonb
from restore_my_progress_retired_evidence import connect, dev_writer, fetch, native_month, preservation
from restore_production_plan_coverage import read_plan, secure_folder

PLACEMENT = ('week_ref', 'group_ref', 'module_ref', 'week_title', 'group_title', 'component_ref', 'legacy_component_ref')


def validate(reference, target=None):
    for graph in (reference, target):
        if graph is None:
            continue
        p = graph['progress']
        if (p.get('kind') != 'component' or p.get('component_type') != 'reading'
                or p.get('source_system') or p.get('deleted_at') or p.get('actual_seconds') is not None
                or p.get('accepted') is not True or not p.get('submitted_at') or not p.get('component_ref')
                or any(p.get(k) for k in ('free_course_ref', 'free_component_ref', 'quiz_ref', 'sync_run_id'))
                or any(graph[g] for g in ('sources', 'journal', 'segments'))):
            raise ValueError('Only active unlinked native reading attempts admitted')
    if target:
        if reference['uuid'] != target['uuid']:
            raise ValueError('Owner mismatch')
        ignored = set(PLACEMENT) | {'ssot_updated_at'}
        if any(v != target['progress'].get(k) for k, v in reference['progress'].items() if k not in ignored):
            raise ValueError('Attempt or timing differs beyond placement')


def state(db, owner):
    return db.execute('SELECT to_jsonb(p) record FROM "Learner".learner_progress_entries p WHERE learner_id=%s ORDER BY id', [owner]).fetchall()


def check_scope(db, reference, owner):
    p = reference['progress']
    plan = [r for r in read_plan(db, learner_ids=[owner]) if r['component_id'] == p['component_ref']
            and str(r['module_id']) == str(p['module_ref'])]
    if len(plan) != 1:
        raise ValueError('Original activity must have one existing assigned module placement')
    component = db.execute('SELECT status,type FROM curriculum.components WHERE id=%s', [p['component_ref']]).fetchone()
    if component != {'status': 'active', 'type': 'reading'}:
        raise ValueError('Original component is not active reading')
    latest = db.execute('SELECT event_type FROM "Learner".manual_month_finalization_events WHERE learner_id=%s AND report_month=%s ORDER BY id DESC LIMIT 1', [owner, native_month(p)]).fetchone()
    if latest and latest['event_type'] == 'finalized':
        raise ValueError('Finalized month requires separate review')
    return plan[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--plan', type=Path, required=True)
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument('--rehearse', action='store_true')
    modes.add_argument('--apply', action='store_true')
    args = ap.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.plan.resolve().is_relative_to(private):
        raise ValueError('Private plan required')
    plan = json.loads(args.plan.read_text())
    if not 1 <= len(plan) <= 2 or len({r['production']['uuid'] for r in plan}) != 1:
        raise ValueError('Single owner, at most two exact native corrections')
    prod, dev = connect('production'), connect('development')
    try:
        for item in plan:
            validate(item['production'], item.get('development'))
        ids = [r['production']['progress']['id'] for r in plan]
        if fetch(prod, ids) != {r['production']['progress']['id']: r['production'] for r in plan}:
            raise ValueError('Production reference changed')
        expected = {r['development']['progress']['id']: r['development'] for r in plan if r.get('development')}
        if fetch(dev, ids) != expected:
            raise ValueError('Development preimage changed')
        owner = dev.execute('SELECT id FROM ONLY "Learner".learners WHERE uuid::text=%s', [plan[0]['production']['uuid']]).fetchone()['id']
        for item in plan:
            check_scope(dev, item['production'], owner)
            if not item.get('development'):
                p = item['production']['progress']
                if dev.execute('SELECT 1 FROM "Learner".learner_progress_entries WHERE learner_id=%s AND submitted_at=%s AND kind=%s', [owner, p['submitted_at'], p['kind']]).fetchone():
                    raise ValueError('Equivalent attempt requires review')
                if prod.execute('SELECT 1 FROM "Learner".learner_activity_documents WHERE progress_id=%s', [p['id']]).fetchone():
                    raise ValueError('Missing document lineage requires review')
        baseline = state(dev, owner)
        folder = secure_folder('my-progress-native-reference')
        (folder / 'plan.private.json').write_text(json.dumps(plan))
    finally:
        prod.close(); dev.close()
    if not (args.apply or args.rehearse):
        print(json.dumps({'reviewed': len(plan), 'folder': str(folder)})); return
    db = dev_writer()
    try:
        db.execute('SELECT id FROM ONLY "Learner".learners WHERE id=%s FOR UPDATE', [owner]).fetchone()
        db.execute('LOCK TABLE "Learner".learner_progress_entries IN SHARE ROW EXCLUSIVE MODE')
        if state(db, owner) != baseline:
            raise ValueError('Owner progress changed')
        guard = preservation(db, expected)
        before = deepcopy(baseline)
        after_expected = {r['record']['id']: r['record'] for r in deepcopy(baseline)}
        new_ids = []
        for item in plan:
            source = item['production']['progress']
            check_scope(db, item['production'], owner)
            if item.get('development'):
                pid = source['id']
                fields = {k: source.get(k) for k in PLACEMENT}
                # Keep Dev's existing schema links; original reference placement
                # drives native attempt grouping. No plan or timing is rewritten.
                sets = ','.join('"'+k+'"=%s' for k in fields)
                db.execute('UPDATE "Learner".learner_progress_entries SET '+sets+' WHERE id=%s', [*fields.values(), pid])
                after_expected[pid].update(fields)
            else:
                # Dev owns identity through learner_id; these two legacy
                # identity columns do not exist in its canonical table.
                values = {k: v for k, v in source.items() if k not in ('id', 'entry_order', 'aptem_id', 'enrolment_id')}
                values['learner_id'] = owner
                values['entry_order'] = max(r['record']['entry_order'] for r in baseline) + 1
                columns = ','.join('"'+k+'"' for k in values)
                row = db.execute('INSERT INTO "Learner".learner_progress_entries ('+columns+') SELECT '+columns+' FROM jsonb_populate_record(NULL::"Learner".learner_progress_entries,%s::jsonb) RETURNING to_jsonb(learner_progress_entries) record', [Jsonb(values)]).fetchone()['record']
                if any(row.get(k) != v for k, v in values.items() if k != 'ssot_updated_at'):
                    raise ValueError('Inserted reference fields changed')
                new_ids.append(row['id']); after_expected[row['id']] = row
        after = state(db, owner)
        normal = lambda records: {r['record']['id']: {k:v for k,v in r['record'].items() if k!='ssot_updated_at'} for r in records}
        if normal(after) != normal([{'record': r} for r in after_expected.values()]):
            raise ValueError('Unrelated progress changed')
        # Exclude the new exact reference row from the preservation fingerprint.
        extended = {**expected, **fetch(db, new_ids)}
        if preservation(db, extended) != guard:
            raise ValueError('History, documents, Free Courses or plan changed')
        (folder / 'before-after.private.json').write_text(json.dumps({'before': before, 'after': after, 'guard': guard}, default=str))
        db.commit() if args.apply else db.rollback()
    except BaseException:
        db.rollback(); raise
    finally:
        db.close()
    fresh = connect('development')
    try:
        if state(fresh, owner) != (after if args.apply else baseline):
            raise ValueError('Independent verification failed')
    finally:
        fresh.close()
    receipt = {'records': len(plan), 'applied': args.apply, 'rollback_rehearsal': args.rehearse, 'independently_verified': True, 'folder': str(folder)}
    (folder / 'receipt.json').write_text(json.dumps(receipt)); print(json.dumps(receipt))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__, 'guard': str(error) if isinstance(error, ValueError) else None}))
        raise SystemExit(1)
