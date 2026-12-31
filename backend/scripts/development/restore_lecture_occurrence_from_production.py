"""Restore one explicitly approved completed occurrence in development only.

Preview by default. Apply rehearses with rollback, checks source/destination
drift, then commits and verifies through a fresh read-only connection. No Graph,
HTTP, mail, Django startup, curriculum creation or assignment changes.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

from psycopg import sql
from psycopg.types.json import Jsonb

from sync_shared_learner_attendance import connect, digest, private_folder, protected_state

TABLES = ('curriculum.live_session_occurrences', 'curriculum.live_session_attendance',
          'curriculum.live_session_learner_attendance', '"Learner".learner_attendance_details')
FIELDS = ('status', 'actual_start', 'actual_end', 'participant_count',
          'artifacts_synced_at', 'attendance_report_id')


def records(db, table, occurrence):
    key = 'id' if table == TABLES[0] else 'occurrence_id'
    return [row['body'] for row in db.execute(
        f'SELECT to_jsonb(t) body FROM {table} t WHERE {key}=%s ORDER BY id', [occurrence])]


def owners(db):
    return {r['uuid']: r for r in db.execute('''SELECT id,uuid::text,aptem_id,enrolment_id,
        lower(btrim(email)) email FROM ONLY "Learner".learners''')}


def untouched(db, occurrence):
    result = {}
    for table in TABLES:
        key = 'id' if table == TABLES[0] else 'occurrence_id'
        result[table] = db.execute(f'''SELECT count(*) n,
            md5(coalesce(string_agg(h,',' ORDER BY h),'')) hash FROM
            (SELECT md5(to_jsonb(t)::text) h FROM {table} t
             WHERE {key} IS DISTINCT FROM %s) q''', [occurrence]).fetchone()
    return result


def prepare(p, d, occurrence):
    original = {t: records(p, t, occurrence) for t in TABLES}
    before = {t: records(d, t, occurrence) for t in TABLES}
    if len(original[TABLES[0]]) != 1 or len(before[TABLES[0]]) != 1:
        raise RuntimeError('Occurrence must exist exactly once in both environments')
    a, b = original[TABLES[0]][0], before[TABLES[0]][0]
    if a['status'] != 'completed' or b['status'] != 'cancelled' or not a['attendance_report_id']:
        raise RuntimeError('Expected completed source and cancelled destination')
    if not a['actual_start'] or not a['actual_end']:
        raise RuntimeError('Source completion evidence missing')
    if {k: v for k, v in a.items() if k not in FIELDS} != {k: v for k, v in b.items() if k not in FIELDS}:
        raise RuntimeError('Meeting identity, links, schedule or unrelated fields differ')
    if any(before[t] for t in TABLES[1:]):
        raise RuntimeError('Destination attendance already exists; do not overwrite it')
    po, do = owners(p), owners(d)
    source_ids = {r['id']: u for u, r in po.items()}
    transformed = {TABLES[1]: original[TABLES[1]]}
    touched = set()
    for table in TABLES[2:]:
        columns = {r['name'] for r in d.execute('''SELECT attname name FROM pg_attribute
            WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped''', [table])}
        result = []
        for row in original[table]:
            uuid = source_ids[row['learner_profile_id']]
            if uuid not in do or any(po[uuid][key] != do[uuid][key] for key in ('aptem_id', 'email')):
                raise RuntimeError('Cross-environment learner ownership mismatch')
            if not do[uuid]['enrolment_id']:
                raise RuntimeError('Destination enrolment missing')
            if row['attendance_status'] != 'absent' or row['attended_seconds'] != 0:
                raise RuntimeError('This approved restoration expects saved absences only')
            if row['live_session_id'] != a['live_session_id'] or row['attendance_report_id'] != a['attendance_report_id']:
                raise RuntimeError('Attendance evidence belongs to another meeting/report')
            if any(row.get(key) for key in ('qr_attendance_id', 'parallel_source_occurrence_id', 'monthly_target_id', 'catchup_completed')):
                raise RuntimeError('Additional attendance reference mapping required')
            values = {key: value for key, value in row.items() if key in columns and key != 'id'}
            values['learner_profile_id' if table == TABLES[2] else 'learner_id'] = do[uuid]['id']
            if table == TABLES[2]:
                # Development adds this optional FK; production has no value
                # to map. Do not invent a monthly target for historical rows.
                values.setdefault('monthly_target_id', None)
            result.append(values)
            touched.add(uuid)
        transformed[table] = result
    if not transformed[TABLES[2]] or len(transformed[TABLES[2]]) != len(transformed[TABLES[3]]):
        raise RuntimeError('Expected paired saved register/detail evidence')
    module = {row['module_catalogue_id'] for row in transformed[TABLES[2]]}
    if len(module) != 1 or any(row['module_catalogue_id'] not in module for row in transformed[TABLES[3]]):
        raise RuntimeError('Attendance module scope mismatch')
    source_pairs = {(row['learner_profile_id'], row['session_date']) for row in transformed[TABLES[2]]}
    detail_pairs = {(row['learner_id'], row['session_date']) for row in transformed[TABLES[3]]}
    if source_pairs != detail_pairs or len(source_pairs) != len(transformed[TABLES[2]]):
        raise RuntimeError('Ambiguous or unpaired attendance ownership')
    expected = {TABLES[0]: [{**b, **{key: a[key] for key in FIELDS}}], **transformed}
    return {'source': original, 'before': before, 'expected': expected,
            'owner_mapping': {u: (po[u], do[u]) for u in sorted(touched)}}


def verify(db, occurrence, expected):
    actual = {t: records(db, t, occurrence) for t in TABLES}
    for table in TABLES:
        wanted = expected[table]
        got = actual[table]
        if table in TABLES[2:]:
            got = [{k: v for k, v in r.items() if k != 'id'} for r in got]
        if sorted(map(digest, got)) != sorted(map(digest, wanted)):
            key = 'learner_profile_id' if table == TABLES[2] else 'learner_id' if table == TABLES[3] else 'id'
            expected_by_key = {r[key]: r for r in wanted}
            mismatches = Counter()
            for row in got:
                prior = expected_by_key.get(row[key], {})
                for field in row.keys() | prior.keys():
                    if field not in row or field not in prior or row.get(field) != prior.get(field):
                        mismatches[field] += 1
            raise RuntimeError('Written values differ in ' + table + ': ' + json.dumps(dict(mismatches)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--occurrence', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    p, d = connect('production'), connect('development')
    folder = private_folder()
    try:
        plan = prepare(p, d, args.occurrence)
        (folder / 'restoration-preimages.private.json').write_text(json.dumps(plan), encoding='utf-8')
        summary = {'occurrences': 1, 'evidence_rows': len(plan['expected'][TABLES[1]]),
                   'register_rows': len(plan['expected'][TABLES[2]]),
                   'detail_rows': len(plan['expected'][TABLES[3]]), 'private_folder': str(folder)}
        print(json.dumps(dict(summary, phase='preview')), flush=True)
        if not args.apply:
            return
        for commit in (False, True):
            d.rollback()
            d.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE')
            d.execute("SET LOCAL lock_timeout='3s'")
            d.execute("SET LOCAL statement_timeout='60s'")
            identity = d.execute("SELECT current_database() db,current_setting('neon.branch_id',true) branch").fetchone()
            if identity != {'db': 'neondb', 'branch': 'br-raspy-sky-abvs8lq9'}:
                raise RuntimeError('Write target is not the authorized development database')
            d.execute('SELECT id FROM curriculum.live_session_occurrences WHERE id=%s FOR UPDATE',
                      [args.occurrence]).fetchall()
            d.execute('SELECT id FROM ONLY "Learner".learners WHERE id=ANY(%s) ORDER BY id FOR KEY SHARE',
                      [[pair[1]['id'] for pair in plan['owner_mapping'].values()]]).fetchall()
            p.rollback()
            if prepare(p, d, args.occurrence) != plan:
                raise RuntimeError('Source, destination or ownership changed after preview')
            protected, other = protected_state(d), untouched(d, args.occurrence)
            assignments = sql.SQL(',').join(sql.SQL('{}=s.{}').format(sql.Identifier(k), sql.Identifier(k)) for k in FIELDS)
            d.execute(sql.SQL('UPDATE curriculum.live_session_occurrences t SET {} FROM '
                'jsonb_populate_record(NULL::curriculum.live_session_occurrences,%s) s WHERE t.id=s.id').format(assignments),
                [Jsonb(plan['expected'][TABLES[0]][0])])
            for table in TABLES[1:]:
                rows = plan['expected'][table]
                if not rows:
                    continue
                columns = sql.SQL(',').join(map(sql.Identifier, sorted(rows[0])))
                query = sql.SQL('INSERT INTO {} ({}) SELECT {} FROM jsonb_populate_recordset(NULL::{},%s)').format(
                    sql.SQL(table), columns, columns, sql.SQL(table))
                if d.execute(query, [Jsonb(rows)]).rowcount != len(rows):
                    raise RuntimeError('Unexpected inserted row count')
            verify(d, args.occurrence, plan['expected'])
            if protected_state(d) != protected or untouched(d, args.occurrence) != other:
                raise RuntimeError('Protected history or another occurrence changed')
            if commit:
                d.commit()
            else:
                d.rollback()
            with connect('development') as check:
                if commit:
                    verify(check, args.occurrence, plan['expected'])
                elif {t: records(check, t, args.occurrence) for t in TABLES} != plan['before']:
                    raise RuntimeError('Rehearsal rollback did not preserve original data')
            receipt = dict(summary, phase='committed' if commit else 'rehearsed',
                           protected_history_unchanged=True, other_occurrences_unchanged=True)
            (folder / (receipt['phase'] + '.json')).write_text(json.dumps(receipt), encoding='utf-8')
            print(json.dumps(receipt), flush=True)
    finally:
        p.close()
        d.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'failed', 'error': type(error).__name__,
                          'reason': str(error) if type(error) is RuntimeError else ''}), flush=True)
        raise SystemExit(1)
