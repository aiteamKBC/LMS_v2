"""Restore approved attendance memberships without changing planned-hour values."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
import sync_shared_learner_attendance as core

TABLE = '"Learner".learner_training_plan_modules'


def effective_source(db, uuids):
    result = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('read_production_attendance_memberships.py'))],
        input=json.dumps(uuids), text=True, capture_output=True, cwd=core.ROOT, timeout=180)
    if result.returncode:
        raise RuntimeError('Exact source attendance membership reader failed')
    return {tuple(row) for row in json.loads(result.stdout)}


def snapshots(db):
    return {r['row']['id']: r['row'] for r in db.execute('SELECT to_jsonb(t) row FROM ' + TABLE + ' t')}


def unchanged_state(db):
    tables = ['"Learner".learners', '"Learner".learner_training_plan_weeks',
              '"Learner".learner_training_plan_components', 'curriculum.modules',
              'curriculum.weeks', 'curriculum.components']
    return {table: db.execute("SELECT count(*) n,md5(string_agg(h,',' ORDER BY h)) hash FROM (SELECT md5(to_jsonb(t)::text) h FROM " + table + ' t) q').fetchone() for table in tables}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--differences', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rehearse', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    differences = json.loads(args.differences.read_text())
    p, d = core.connect('production'), core.connect('development')
    try:
        po, do = core.owners(p), core.owners(d)
        modules = {r['module_catalogue_id'] for r in d.execute('SELECT module_catalogue_id FROM curriculum.modules')}
        wanted = sorted({(uuid, row['module']) for uuid, result in differences.items()
            if result.get('status') != 'blocked' and uuid in po and uuid in do
            for row in result['source_only'] if row['source'] == 'microsoft-teams' and row['module'] in modules})
        extra = sorted({(uuid, row['module']) for uuid, result in differences.items()
            if result.get('status') != 'blocked' and uuid in po and uuid in do
            for row in result['dev_only'] if row['source'] == 'microsoft-teams' and row['module'] in modules})
        source_owners = sorted({u for u, _ in wanted + extra})
        source_scope = effective_source(p, source_owners)
        if any(pair not in source_scope for pair in wanted):
            raise RuntimeError('A requested assignment is not current in production')
        before = snapshots(d)
        operations = []
        for uuid, module in wanted:
            matches = [r for r in before.values() if r['learner_id'] == do[uuid]['id'] and r['curriculum_module_id'] == module]
            if len(matches) > 1:
                raise RuntimeError('Ambiguous assignment history')
            if matches and matches[0]['retired_at'] is None:
                continue
            operations.append({'uuid': uuid, 'learner_id': do[uuid]['id'], 'module': module,
                               'before': matches[0] if matches else None,
                               'action': 'reactivate' if matches else 'insert'})
        for uuid, module in extra:
            if (uuid, module) in source_scope:
                raise RuntimeError('Extra lectures belong to a source-assigned module; retirement is not a valid correction')
            matches = [r for r in before.values() if r['learner_id'] == do[uuid]['id'] and r['curriculum_module_id'] == module and r['retired_at'] is None]
            if len(matches) > 1:
                raise RuntimeError('Ambiguous extra assignment')
            if matches:
                operations.append({'uuid': uuid, 'learner_id': do[uuid]['id'], 'module': module,
                                   'before': matches[0], 'action': 'retire'})
        folder = core.private_folder()
        (folder / 'assignment-preimages.private.json').write_text(json.dumps(operations), encoding='utf-8')
        summary = {'learners': len({r['uuid'] for r in operations}), 'inserts': sum(r['before'] is None for r in operations),
                   'reactivations': sum(r['action'] == 'reactivate' for r in operations),
                   'retirements': sum(r['action'] == 'retire' for r in operations), 'private_folder': str(folder)}
        print(json.dumps(summary), flush=True)
        if not operations or not (args.apply or args.rehearse):
            return
        d.rollback()
        d.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE')
        d.execute("SET LOCAL lock_timeout='5s'")
        d.execute('LOCK TABLE ' + TABLE + ',"Learner".learners,curriculum.modules,"Learner".learner_training_plan_weeks,"Learner".learner_training_plan_components IN SHARE ROW EXCLUSIVE MODE')
        if snapshots(d) != before or core.owners(d) != do:
            raise RuntimeError('Development changed after preview')
        preserved, protected = unchanged_state(d), core.protected_state(d)
        saved = []
        for operation in operations:
            if operation['action'] == 'retire':
                row = d.execute('UPDATE ' + TABLE + ' SET retired_at=CURRENT_TIMESTAMP WHERE id=%s RETURNING to_jsonb(learner_training_plan_modules) row', [operation['before']['id']]).fetchone()['row']
                if not row['retired_at'] or {**row, 'retired_at': None} != operation['before']:
                    raise RuntimeError('Unexpected retirement result')
            elif operation['before']:
                row = d.execute('UPDATE ' + TABLE + ' SET retired_at=NULL WHERE id=%s RETURNING to_jsonb(learner_training_plan_modules) row', [operation['before']['id']]).fetchone()['row']
                if row != {**operation['before'], 'retired_at': None}:
                    raise RuntimeError('Unexpected reactivation result')
            else:
                row = d.execute('INSERT INTO ' + TABLE + ' (learner_id,curriculum_module_id,position) SELECT %s,%s,coalesce(max(position),0)+1 FROM ' + TABLE + ' WHERE learner_id=%s RETURNING to_jsonb(learner_training_plan_modules) row', [operation['learner_id'], operation['module'], operation['learner_id']]).fetchone()['row']
            saved.append(row)
        touched = {r['id'] for r in saved}
        if {k:v for k,v in snapshots(d).items() if k not in touched} != {k:v for k,v in before.items() if k not in touched}:
            raise RuntimeError('An unrelated assignment changed')
        if unchanged_state(d) != preserved or core.protected_state(d) != protected:
            raise RuntimeError('Hours, content, plan children or protected history changed')
        fresh = core.connect('production')
        try:
            if effective_source(fresh, source_owners) != source_scope:
                raise RuntimeError('Production assignment changed')
        finally:
            fresh.close()
        (folder / 'assignment-verified.private.json').write_text(json.dumps(saved), encoding='utf-8')
        if args.apply:
            d.commit()
            current = snapshots(d)
            if any(current.get(r['id']) != r for r in saved) or unchanged_state(d) != preserved:
                raise RuntimeError('Postcommit assignment verification failed')
        else:
            d.rollback()
        status = 'COMMITTED_AND_VERIFIED' if args.apply else 'REHEARSED_ROLLED_BACK'
        (folder / 'assignment-status.json').write_text(json.dumps({'status':status, **summary}), encoding='utf-8')
        (folder / 'selected.private.json').write_text(json.dumps(sorted({r['uuid'] for r in operations})), encoding='utf-8')
        print(json.dumps({'status':status}), flush=True)
    finally:
        p.close()
        d.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status':'FAILED','error':type(error).__name__,
                          'guard':str(error) if type(error) is RuntimeError else None}), flush=True)
        raise SystemExit(1)
