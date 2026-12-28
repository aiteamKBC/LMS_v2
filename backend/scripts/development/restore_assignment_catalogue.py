"""Restore explicitly approved assignment catalogue dependencies to canonical Dev.

No existing catalogue row is overwritten, no Teams objects are created, and no
legacy KSB or learner relationship columns are reintroduced.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import rehearse_accepted_assignments as base
from rehearse_merged_assignments import insert_json
from restore_shared_assignment_records import protected
from restore_assignment_week_links import guard_owners
from psycopg import sql

KEYS = {'cohorts': 'cohort_id', 'groups': 'group_id', 'modules': 'module_catalogue_id', 'weeks': 'id', 'components': 'id'}


def collect(p, d, folder):
    cases = json.loads((folder / 'missing-catalogue-approved-exclusion-check.private.json').read_text())
    mids = sorted({r['module'] for r in cases})
    cids = sorted({r['component'] for r in cases})
    source = {}
    source['modules'] = [r['record'] for r in p.execute('SELECT to_jsonb(m) record FROM curriculum.modules m WHERE module_catalogue_id=ANY(%s)', [mids])]
    source['weeks'] = [r['record'] for r in p.execute('SELECT to_jsonb(w) record FROM curriculum.weeks w WHERE module_catalogue_id=ANY(%s)', [mids])]
    source['components'] = [r['record'] for r in p.execute('SELECT to_jsonb(c) record FROM curriculum.components c WHERE id=ANY(%s)', [cids])]
    if len(source['modules']) != 8 or len(source['components']) != len(cids):
        raise RuntimeError('Approved catalogue identities changed')
    if any(r.get('deleted_at') for r in source['modules']):
        raise RuntimeError('Archived source modules require a separate history mapping')
    if p.execute('SELECT 1 FROM curriculum.ksb_mappings WHERE component_id=ANY(%s) LIMIT 1', [cids]).fetchone():
        raise RuntimeError('New source KSB mappings require canonical mapping review')
    for table, field in (('cohorts', 'cohort_id'), ('groups', 'group_id')):
        ids = sorted({r[field] for r in source['modules'] if r.get(field)})
        present = {r[field] for r in d.execute(sql.SQL('SELECT {} FROM curriculum.{} WHERE {}=ANY(%s)').format(sql.Identifier(field), sql.Identifier(table), sql.Identifier(field)), [ids])}
        source[table] = [r['record'] for r in p.execute(sql.SQL('SELECT to_jsonb(t) record FROM curriculum.{} t WHERE {}=ANY(%s)').format(sql.Identifier(table), sql.Identifier(field)), [sorted(set(ids)-present)])]
    prepared = {}
    for table, key in KEYS.items():
        columns = base.columns(d, 'curriculum.' + table)
        prepared[table] = []
        for original in source[table]:
            if d.execute(sql.SQL('SELECT 1 FROM curriculum.{} WHERE {}=%s').format(sql.Identifier(table), sql.Identifier(key)), [original[key]]).fetchone():
                raise RuntimeError('An approved missing catalogue identity now exists')
            row = {k: v for k, v in original.items() if k in columns}
            # Legacy optional relationships used empty strings; canonical FKs
            # represent no relationship with NULL, never a fabricated parent.
            for relation in ('programme_id','cohort_id','group_id'):
                if relation in row and isinstance(row[relation],str) and not row[relation].strip():
                    row[relation] = None
            if table in ('modules', 'weeks', 'components'):
                # All eight parents are live. Source's actual child visibility
                # excludes every deleted child, including stale parent stamps.
                row['status'] = 'inactive' if original.get('deleted_at') else 'active'
            elif 'status' not in row:
                row['status'] = 'active'
            if table == 'modules':
                email, name = (str(original.get(k) or '').strip() for k in ('tutor_email','tutor_name'))
                tutors = d.execute('SELECT id FROM curriculum.tutors WHERE lower(trim(email))=lower(%s)', [email]).fetchall() if email else d.execute('SELECT id FROM curriculum.tutors WHERE lower(trim(name))=lower(%s)', [name]).fetchall() if name else []
                if (email or name) and len(tutors) != 1:
                    raise RuntimeError('Source tutor has no unique canonical identity')
                row['tutor_id'] = tutors[0]['id'] if tutors else None
                if original.get('calendar_policy') is not None:
                    raise RuntimeError('Legacy calendar policy requires an explicit canonical mapping')
            if table in ('modules','cohorts'):
                row.setdefault('calendar_country_code', None)
                row.setdefault('observe_public_holidays', None)
                row.setdefault('weekend_days_mode', 'inherit')
                row.setdefault('weekend_days', [])
            prepared[table].append(row)
    return {'source': source, 'records': prepared, 'modules': mids, 'components': cids}


def preservation(db, owners, records):
    state = protected(db, owners)
    for table, key in KEYS.items():
        ids = [r[key] for r in records.get(table, [])]
        state['curriculum.' + table] = db.execute(sql.SQL("SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) h FROM "
            '(SELECT md5(to_jsonb(t)::text) h FROM curriculum.{} t WHERE NOT({}=ANY(%s))) x').format(sql.Identifier(table),sql.Identifier(key)), [ids]).fetchone()
    return state


def validate_dates(w, folder, manifest):
    import psycopg
    from home_runtime_parity import bootstrap
    connect, sock, create = psycopg.connect, socket.socket.connect, socket.create_connection
    reference = json.loads((folder.parent / 'shared-assignment-parity-20261226T164858828418Z/production-projection.private.json').read_text())
    expected = {}
    for learner in reference['learners'].values():
        for row in learner.get('native', []):
            if row['id'] in manifest['components']:
                value = {k: row.get(k) for k in ('date','date_source','date_needs_review','week_start','week_end')}
                if row['id'] in expected and expected[row['id']] != value:
                    raise RuntimeError('Source scheduling is learner-dependent')
                expected[row['id']] = value
    revision = subprocess.check_output(['git','rev-parse','HEAD'], cwd=ROOT, text=True).strip()
    ro = None
    try:
        ro, gateway, _, _ = bootstrap('development', revision, neon_only=True)
        gateway.read_connection = w
        from django.db import connections
        from learner_api.builder_activity_dates import read_builder_activity_dates
        with connections['enrolment'].cursor() as cursor:
            dates = read_builder_activity_dates(cursor, manifest['modules'])
        actual = {cid: {k: dates.get(cid,{}).get(k) for k in ('date','date_source','date_needs_review','week_start','week_end')} for cid in manifest['components']}
        base.save(folder, 'catalogue-staged-schedules.private.json', {'source': expected, 'staged_development': actual})
        if actual != expected or gateway.calls['blocked_nonread'] or gateway.network_blocks['count']:
            raise RuntimeError('Staged assignment schedules do not match source service')
    finally:
        if ro is not None:
            ro.close()
        psycopg.connect, socket.socket.connect, socket.create_connection = connect, sock, create


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    p, w = base.connect('production'), base.dev_writer()
    committed = False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:
            raise RuntimeError('Another reconciliation is running')
        manifest = collect(p, w, folder)
        digest = base.digest(manifest)
        if args.apply:
            receipt = json.loads((folder/'catalogue-rehearsal.json').read_text())
            if receipt.get('status') != 'PASS' or not receipt.get('rollback_verified') or receipt.get('digest') != digest:
                raise RuntimeError('Exact successful catalogue rehearsal required')
        owners = guard_owners(w, folder, [])
        before = preservation(w, owners, {})
        base.save(folder, 'catalogue-manifest.private.json', manifest)
        base.save(folder, 'catalogue-protected-before.private.json', before)
        for table, rows in manifest['records'].items():
            for row in rows:
                insert_json(w, 'curriculum.' + table, row)
        print(json.dumps({'stage':'staged_catalogue','counts':{k:len(v) for k,v in manifest['records'].items()}}), flush=True)
        validate_dates(w, folder, manifest)
        post = {}
        for table, key in KEYS.items():
            ids = [r[key] for r in manifest['records'][table]]
            post[table] = [r['record'] for r in w.execute(sql.SQL('SELECT to_jsonb(t) record FROM curriculum.{} t WHERE {}=ANY(%s) ORDER BY {}').format(sql.Identifier(table),sql.Identifier(key),sql.Identifier(key)), [ids])]
            if any(any(actual[k] != v for k,v in proposed.items()) for proposed in manifest['records'][table] for actual in post[table] if actual[key] == proposed[key]):
                raise RuntimeError('Canonical insertion changed source fields')
        after = preservation(w, owners, manifest['records'])
        base.save(folder, 'catalogue-protected-after.private.json', after)
        if after != before:
            raise RuntimeError('Existing data changed during catalogue insertion')
        p.rollback()
        p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        # Revalidate raw source definitions while retaining Dev inserts for readback.
        for table, key in KEYS.items():
            ids = [r[key] for r in manifest['source'][table]]
            fresh = [r['record'] for r in p.execute(sql.SQL('SELECT to_jsonb(t) record FROM curriculum.{} t WHERE {}=ANY(%s)').format(sql.Identifier(table),sql.Identifier(key)),[ids])]
            if sorted(fresh,key=lambda r:r[key]) != sorted(manifest['source'][table],key=lambda r:r[key]):
                raise RuntimeError('Late source catalogue drift')
        base.save(folder, 'catalogue-' + ('commit' if args.apply else 'rehearsal') + '-postimages.private.json', post)
        if args.apply:
            w.commit()
            committed = True
        else:
            w.rollback()
        w.close()
        w = None
        verify = base.connect('development')
        try:
            for table, key in KEYS.items():
                ids = [r[key] for r in manifest['records'][table]]
                rows = [r['record'] for r in verify.execute(sql.SQL('SELECT to_jsonb(t) record FROM curriculum.{} t WHERE {}=ANY(%s) ORDER BY {}').format(sql.Identifier(table),sql.Identifier(key),sql.Identifier(key)),[ids])]
                if rows != (post[table] if args.apply else []):
                    raise RuntimeError('Independent catalogue readback failed')
            if preservation(verify, owners, manifest['records']) != before:
                raise RuntimeError('Independent catalogue preservation failed')
        finally:
            verify.close()
        receipt = {'status':'PASS','digest':digest,'committed':committed,'rollback_verified':not args.apply,
                   'counts':{k:len(v) for k,v in post.items()},'existing_data_unchanged':True,'source_schedule_parity':True}
        base.save(folder, 'catalogue-commit.json' if args.apply else 'catalogue-rehearsal.json', receipt)
        print(json.dumps(receipt), flush=True)
    except Exception as exc:
        base.save(folder, 'catalogue-error.private.json', {'error':type(exc).__name__,'detail':str(exc),'committed':committed})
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
        print(json.dumps({'status':'BLOCKED','error':type(exc).__name__}))
        raise SystemExit(1)
