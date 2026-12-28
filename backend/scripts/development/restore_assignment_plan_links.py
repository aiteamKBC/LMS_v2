"""Rehearsed canonical assignment-plan additions; no catalogue or learner edits."""
import argparse
import json
import os
from pathlib import Path
import sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import rehearse_accepted_assignments as base
from restore_shared_assignment_records import protected
from restore_assignment_week_links import source_assignment, guard_owners
from psycopg.types.json import Jsonb

TABLES = {k: '"Learner".learner_training_plan_' + k for k in ('modules', 'weeks', 'components')}


def prepare(p, d, cases):
    result = []
    for case in cases:
        source = source_assignment(p, case['uuid'], case['component'])
        if len(source) != 1:
            raise RuntimeError('Production Home assignment ownership changed')
        definition = d.execute('''SELECT c.id,c.week_id,c.module_catalogue_id,c.status,w.status week_status,m.status module_status
            FROM curriculum.components c JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
            JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id WHERE c.id=%s AND c.type='assignment' ''', [case['component']]).fetchone()
        if not definition or any(definition[k] != 'active' for k in ('status','week_status','module_status')):
            raise RuntimeError('Canonical assignment catalogue is missing or inactive')
        if any(definition[k] != source[0][k] for k in ('id','week_id','module_catalogue_id')):
            raise RuntimeError('Source/destination authoring identities differ')
        owner = d.execute('''SELECT l.id,l.uuid::text,l.learner_type,l.enrolment_id,u.uuid::text account_uuid
            FROM ONLY "Learner".learners l JOIN enrolment."Created_users" u ON u.id=l.enrolment_id WHERE l.uuid::text=%s''', [case['uuid']]).fetchone()
        if not owner or owner['uuid'] != owner['account_uuid']:
            raise RuntimeError('Canonical owner/account identity differs')
        existing = base.owned_plan(d, owner['id'], case['component'])
        if existing:
            raise RuntimeError('Assignment is already owned; no duplicate insertion')
        modules = d.execute('SELECT to_jsonb(m) record FROM ' + TABLES['modules'] + ' m WHERE learner_id=%s AND curriculum_module_id=%s', [owner['id'], definition['module_catalogue_id']]).fetchall()
        if len(modules) > 1 or modules and modules[0]['record']['retired_at'] is not None:
            raise RuntimeError('Existing module relationship is ambiguous or retired')
        module = modules[0]['record'] if modules else None
        weeks = d.execute('SELECT to_jsonb(w) record FROM ' + TABLES['weeks'] + ' w WHERE plan_module_id=%s AND curriculum_week_id=%s', [module['id'], definition['week_id']]).fetchall() if module else []
        if len(weeks) > 1:
            raise RuntimeError('Existing authored week relationship is ambiguous')
        result.append({'owner': owner, 'source': source[0], 'module': module, 'week': weeks[0]['record'] if weeks else None})
    return result


def preservation(db, owners, excluded):
    state = protected(db, owners)
    for name, table in TABLES.items():
        state[table] = db.execute("SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) h FROM "
            '(SELECT md5(to_jsonb(t)::text) h FROM ' + table + ' t WHERE NOT(id=ANY(%s))) x', [excluded.get(name, [])]).fetchone()
    return state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--restored-catalogue', action='store_true')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    ledger = json.loads((folder / 'availability-cases.private.json').read_text())
    causes = ('absent_from_dev_catalogue',) if args.restored_catalogue else ('module_unassigned', 'component_unassigned_in_existing_owned_week')
    prefix = 'catalogue-plan-additions' if args.restored_catalogue else 'plan-additions'
    cases = [{'uuid': r['uuid'], 'component': c['component']} for r in ledger for c in r['cases'] if c['cause'] in causes]
    if len(cases) != (37 if args.restored_catalogue else 39):
        raise RuntimeError('Approved existing-catalogue population changed')
    p, w = base.connect('production'), base.dev_writer()
    committed = False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:
            raise RuntimeError('Another reconciliation is running')
        w.execute('LOCK TABLE ' + ','.join(TABLES.values()) + ' IN SHARE ROW EXCLUSIVE MODE')
        # Keep the catalogue fingerprint stable against concurrent authoring.
        # Same-transaction trigger writes remain visible to the exact guard.
        w.execute('LOCK TABLE curriculum.components IN SHARE MODE NOWAIT')
        prepared = prepare(p, w, cases)
        digest = base.digest(prepared)
        if args.apply:
            receipt = json.loads((folder / (prefix + '-rehearsal.json')).read_text())
            if receipt.get('status') != 'PASS' or not receipt.get('rollback_verified') or receipt.get('digest') != digest:
                raise RuntimeError('Exact successful rehearsal required')
        owners = guard_owners(w, folder, [r['owner']['id'] for r in prepared])
        before = preservation(w, owners, {})
        base.save(folder, prefix + '-manifest.private.json', prepared)
        base.save(folder, prefix + '-protected-before.private.json', before)
        inserted = {name: [] for name in TABLES}
        module_cache, week_cache = {}, {}
        print(json.dumps({'stage': 'verified_baseline', 'assignments': len(prepared)}), flush=True)
        for row in prepared:
            owner, source = row['owner'], row['source']
            mk = (owner['id'], source['module_catalogue_id'])
            module = row['module'] or module_cache.get(mk)
            if module is None:
                module = w.execute('INSERT INTO ' + TABLES['modules'] + ''' (learner_id,curriculum_module_id,position)
                    SELECT %s,%s,coalesce(max(position),-1)+1 FROM ''' + TABLES['modules'] + ''' WHERE learner_id=%s
                    RETURNING to_jsonb(learner_training_plan_modules) record''', [owner['id'], source['module_catalogue_id'], owner['id']]).fetchone()['record']
                module_cache[mk] = module
                inserted['modules'].append(module)
            wk = (module['id'], source['week_id'])
            week = row['week'] or week_cache.get(wk)
            if week is None:
                week = w.execute('INSERT INTO ' + TABLES['weeks'] + ''' (plan_module_id,curriculum_week_id,position)
                    SELECT %s,%s,coalesce(max(position),-1)+1 FROM ''' + TABLES['weeks'] + ''' WHERE plan_module_id=%s
                    RETURNING to_jsonb(learner_training_plan_weeks) record''', [module['id'], source['week_id'], module['id']]).fetchone()['record']
                week_cache[wk] = week
                inserted['weeks'].append(week)
            component = w.execute('INSERT INTO ' + TABLES['components'] + ''' (plan_week_id,curriculum_component_id,position)
                SELECT %s,%s,coalesce(max(position),-1)+1 FROM ''' + TABLES['components'] + ''' WHERE plan_week_id=%s
                RETURNING to_jsonb(learner_training_plan_components) record''', [week['id'], source['id'], week['id']]).fetchone()['record']
            inserted['components'].append(component)
            w.execute('''INSERT INTO "Learner".learner_activity_revisions
                (learner_id,progress_id,report_month,source_system,source_ref,change_kind,before_snapshot,after_snapshot,actor,changed_at)
                VALUES (%s,NULL,NULL,'assignment_parity_restore',%s,'owned_assignment_link_restored','{}'::jsonb,%s,%s,clock_timestamp())''',
                [owner['id'], str(component['id']), Jsonb({'module': module, 'week': week, 'component': component}), folder.name])
        exclusions = {k: [r['id'] for r in rows] for k, rows in inserted.items()}
        after = preservation(w, owners, exclusions)
        base.save(folder, prefix + '-protected-after.private.json', after)
        if after != before:
            raise RuntimeError('Existing learner data, KSBs, hours or curriculum changed')
        for table, rows in inserted.items():
            actual = w.execute('SELECT to_jsonb(t) record FROM ' + TABLES[table] + ' t WHERE id=ANY(%s) ORDER BY id', [exclusions[table]]).fetchall()
            if [r['record'] for r in actual] != sorted(rows, key=lambda r: r['id']):
                raise RuntimeError('Inserted graph postimage mismatch')
        p.rollback()
        p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if any(source_assignment(p, r['owner']['uuid'], r['source']['id']) != [r['source']] for r in prepared):
            raise RuntimeError('Late source ownership drift')
        base.save(folder, prefix + '-' + ('commit' if args.apply else 'rehearsal') + '-postimages.private.json', inserted)
        if args.apply:
            w.commit()
            committed = True
        else:
            w.rollback()
        w.close()
        w = None
        verify = base.connect('development')
        try:
            for table, rows in inserted.items():
                actual = verify.execute('SELECT to_jsonb(t) record FROM ' + TABLES[table] + ' t WHERE id=ANY(%s) ORDER BY id', [exclusions[table]]).fetchall()
                expected = sorted(rows, key=lambda r: r['id']) if args.apply else []
                if [r['record'] for r in actual] != expected:
                    raise RuntimeError('Independent graph readback failed')
            if preservation(verify, owners, exclusions) != before:
                raise RuntimeError('Independent preservation failed')
        finally:
            verify.close()
        receipt = {'status': 'PASS', 'digest': digest, 'committed': committed, 'rollback_verified': not args.apply,
                   'inserted': {k: len(v) for k,v in inserted.items()}, 'existing_data_unchanged': True}
        base.save(folder, prefix + ('-commit.json' if args.apply else '-rehearsal.json'), receipt)
        print(json.dumps(receipt), flush=True)
    except Exception as exc:
        base.save(folder, prefix + '-error.private.json', {'error': type(exc).__name__, 'detail': str(exc), 'committed': committed})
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
