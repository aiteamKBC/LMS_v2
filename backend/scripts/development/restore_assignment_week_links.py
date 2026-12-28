"""Move explicitly approved stale assignment links within their owned module."""
import argparse
import ast
import json
import os
from pathlib import Path
import sys
import subprocess

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import rehearse_accepted_assignments as base
from restore_shared_assignment_records import protected
from psycopg.types.json import Jsonb

TABLE = '"Learner".learner_training_plan_components'


def guard_owners(db, folder, affected):
    prior = json.loads((folder / 'protected-repair-owners.private.json').read_text())
    if sum(len(r['repairs']) for r in prior) != 60:
        raise RuntimeError('Prior 60-repair protection manifest is incomplete')
    actual = db.execute('SELECT id,uuid::text FROM ONLY "Learner".learners WHERE uuid::text=ANY(%s)', [[r['uuid'] for r in prior]]).fetchall()
    if {r['uuid']: r['id'] for r in actual} != {r['uuid']: r['id'] for r in prior}:
        raise RuntimeError('Prior repaired canonical identities changed')
    owners = sorted(set(affected) | {r['id'] for r in actual})
    # Lock the affected graphs and all earlier repaired learners. Unrelated
    # draft autosaves remain outside this mutation's scope.
    db.execute('SELECT id FROM ' + base.PROGRESS + ' WHERE learner_id=ANY(%s) ORDER BY id FOR SHARE', [owners]).fetchall()
    return owners


def source_assignment(p, uuid, component):
    # Production Home deliberately uses the legacy JSON plan ahead of the
    # normalized mirror. Verify through its actual pinned query, not that mirror.
    source = subprocess.check_output(['git', 'show', 'origin/main:backend/learner_api/overview_week.py'], cwd=ROOT, text=True)
    expression = next(n.value for n in ast.parse(source).body if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == 'HOME_SUBJECTS_SQL' for t in n.targets))
    sql = ast.literal_eval(expression)
    owner = p.execute('SELECT enrolment_id FROM ONLY "Learner".learners WHERE uuid::text=%s', [uuid]).fetchone()
    if not owner or owner['enrolment_id'] is None:
        raise RuntimeError('Source Home owner unavailable')
    return p.execute('''SELECT c.id,c.week_id,c.module_catalogue_id,%s::text uuid
        FROM curriculum.components c JOIN (''' + sql + ''') home(module_id,title,current_plan)
          ON home.module_id=c.module_catalogue_id AND home.current_plan
        JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
        WHERE c.id=%s AND c.type='assignment' AND c.deleted_at IS NULL AND w.deleted_at IS NULL''',
        [uuid, owner['enrolment_id'], component]).fetchall()


def prepare(p, d, cases):
    moves, positions = [], {}
    for case in cases:
        source = source_assignment(p, case['uuid'], case['component'])
        rows = d.execute('''SELECT l.id owner_id,l.uuid::text,to_jsonb(pc) before,c.week_id,c.module_catalogue_id,
            current.id destination_week,m.id plan_module,c.status component_status,sw.status saved_status,cw.status current_status,m.retired_at
            FROM ONLY "Learner".learners l JOIN "Learner".learner_training_plan_modules m ON m.learner_id=l.id
            JOIN "Learner".learner_training_plan_weeks w ON w.plan_module_id=m.id
            JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=w.id
            JOIN curriculum.components c ON c.id=pc.curriculum_component_id AND c.module_catalogue_id=m.curriculum_module_id
            JOIN curriculum.weeks sw ON sw.id=w.curriculum_week_id AND sw.module_catalogue_id=m.curriculum_module_id
            JOIN "Learner".learner_training_plan_weeks current ON current.plan_module_id=m.id AND current.curriculum_week_id=c.week_id
            JOIN curriculum.weeks cw ON cw.id=current.curriculum_week_id AND cw.module_catalogue_id=m.curriculum_module_id
            WHERE l.uuid::text=%s AND c.id=%s AND c.type='assignment' ''', [case['uuid'], case['component']]).fetchall()
        if len(source) != 1 or len(rows) != 1:
            raise RuntimeError('Source or canonical destination ownership is ambiguous')
        row = rows[0]
        if any(source[0][k] != row[k] for k in ('uuid', 'week_id', 'module_catalogue_id')):
            raise RuntimeError('Authored assignment identity differs')
        if row['retired_at'] or row['saved_status'] != 'inactive' or row['component_status'] != 'active' or row['current_status'] != 'active':
            raise RuntimeError('Approved inactive-to-active move prerequisites changed')
        if row['destination_week'] == row['before']['plan_week_id']:
            raise RuntimeError('Assignment is already in the authored week')
        week = row['destination_week']
        if week not in positions:
            positions[week] = d.execute('SELECT coalesce(max(position),-1) n FROM ' + TABLE + ' WHERE plan_week_id=%s', [week]).fetchone()['n']
        positions[week] += 1
        row['after'] = {**row['before'], 'plan_week_id': week, 'position': positions[week]}
        row['source'] = source[0]
        moves.append(row)
    if len(moves) != 29 or len({r['before']['id'] for r in moves}) != 29:
        raise RuntimeError('Explicitly approved 29-link scope changed')
    return moves


def unchanged(db, owners, ids):
    state = protected(db, owners)
    state[TABLE] = db.execute('''SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) h
        FROM (SELECT md5(to_jsonb(t)::text) h FROM ''' + TABLE + ' t WHERE NOT(id=ANY(%s))) x', [ids]).fetchone()
    return state


def links(db, ids):
    return {r['record']['id']: r['record'] for r in db.execute('SELECT to_jsonb(t) record FROM ' + TABLE + ' t WHERE id=ANY(%s)', [ids])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence path required')
    cases = json.loads((folder / 'inactive-week-move-proof.private.json').read_text())
    p, w = base.connect('production'), base.dev_writer()
    committed = False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:
            raise RuntimeError('Another reconciliation transaction is running')
        w.execute('LOCK TABLE ' + TABLE + ' IN SHARE ROW EXCLUSIVE MODE')
        moves = prepare(p, w, cases)
        digest = base.digest(moves)
        if args.apply:
            receipt = json.loads((folder / 'week-links-rehearsal.json').read_text())
            if receipt.get('status') != 'PASS' or not receipt.get('rollback_verified') or receipt.get('digest') != digest:
                raise RuntimeError('Exact successful rehearsal required')
        ids = [r['before']['id'] for r in moves]
        owners = guard_owners(w, folder, [r['owner_id'] for r in moves])
        before = unchanged(w, owners, ids)
        base.save(folder, 'week-links-manifest.private.json', moves)
        base.save(folder, 'week-links-protected-before.private.json', before)
        print(json.dumps({'stage': 'verified_baseline', 'links': len(ids)}), flush=True)
        for row in moves:
            w.execute('UPDATE ' + TABLE + ' SET plan_week_id=%s,position=%s WHERE id=%s',
                      [row['after']['plan_week_id'], row['after']['position'], row['before']['id']])
            w.execute('''INSERT INTO "Learner".learner_activity_revisions
                (learner_id,progress_id,report_month,source_system,source_ref,change_kind,before_snapshot,after_snapshot,actor,changed_at)
                VALUES (%s,NULL,NULL,'assignment_parity_restore',%s,'owned_assignment_week_moved',%s,%s,%s,clock_timestamp())''',
                [row['owner_id'], str(row['before']['id']), Jsonb(row['before']), Jsonb(row['after']), folder.name])
        expected = {r['after']['id']: r['after'] for r in moves}
        after = unchanged(w, owners, ids)
        base.save(folder, 'week-links-protected-after.private.json', after)
        if links(w, ids) != expected or after != before:
            raise RuntimeError('Link postimages or protected data differ')
        p.rollback()
        p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if any(source_assignment(p, r['uuid'], r['source']['id']) != [r['source']] for r in moves):
            raise RuntimeError('Late source authoring drift')
        if args.apply:
            w.commit()
            committed = True
        else:
            w.rollback()
        w.close()
        w = None
        verify = base.connect('development')
        try:
            wanted = expected if args.apply else {r['before']['id']: r['before'] for r in moves}
            if links(verify, ids) != wanted or unchanged(verify, owners, ids) != before:
                raise RuntimeError('Independent preservation/readback failed')
        finally:
            verify.close()
        receipt = {'status': 'PASS', 'digest': digest, 'links': len(ids), 'committed': committed,
                   'rollback_verified': not args.apply, 'inactive_weeks_preserved': True,
                   'canonical_component_ids_preserved': True, 'other_data_unchanged': True}
        base.save(folder, 'week-links-commit.json' if args.apply else 'week-links-rehearsal.json', receipt)
        print(json.dumps(receipt), flush=True)
    except Exception as exc:
        base.save(folder, 'week-links-error.private.json', {'error': type(exc).__name__, 'detail': str(exc), 'committed': committed})
        raise
    finally:
        if w is not None:
            w.rollback()
            w.close()
        p.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'status': 'BLOCKED', 'error': type(exc).__name__}))
        raise SystemExit(1)
