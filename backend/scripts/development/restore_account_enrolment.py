"""ACCOUNT-RESTORE-02: guarded single-enrolment restoration; no auth writes."""
import argparse
import hashlib
import json
import os
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg import sql
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
BRANCHES = {'production': 'br-lucky-resonance-abhjt0li', 'development': 'br-raspy-sky-abvs8lq9'}
TABLE = 'enrolment."Created_users"'


def connect(env, write=False):
    if write and env != 'development':
        raise RuntimeError('Production writes forbidden')
    values = dict(os.environ)
    for line in (ROOT / 'backend/.env').read_text(encoding='utf-8-sig').splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key, value = line.split('=', 1)
            values.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    db = psycopg.connect(values['NEW_ENDPOINT_URL' if env == 'development' else 'Database_url'],
        row_factory=dict_row, connect_timeout=20,
        options='-c default_transaction_read_only=' + ('off' if write else 'on'),
        application_name='account_restore_02')
    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ ' + ('READ WRITE' if write else 'READ ONLY'))
    ident = db.execute("SELECT current_database() db,current_setting('neon.branch_id',true) branch,current_setting('transaction_read_only') ro").fetchone()
    if ident != {'db': 'neondb', 'branch': BRANCHES[env], 'ro': 'off' if write else 'on'}:
        db.close()
        raise RuntimeError('Unexpected database target')
    db.execute("SET LOCAL statement_timeout='60s'")
    db.execute("SET LOCAL lock_timeout='5s'")
    return db


def source(db, email):
    rows = db.execute('SELECT to_jsonb(t) record FROM ' + TABLE + ' t WHERE id=1649 AND lower(btrim("Email"))=%s', [email]).fetchall()
    if len(rows) != 1 or rows[0]['record'].get('learner_id') is not None:
        raise RuntimeError('Source identity or ownership changed')
    if db.execute('SELECT 1 FROM "Learner".learners WHERE enrolment_id=1649').fetchone():
        raise RuntimeError('Source acquired canonical ownership')
    return rows[0]['record']


def inspect(email):
    with connect('production') as p, connect('development') as d:
        s = source(p, email)
        cols = d.execute("SELECT column_name,data_type FROM information_schema.columns WHERE table_schema='enrolment' AND table_name='Created_users' ORDER BY ordinal_position").fetchall()
        names = {r['column_name'] for r in cols}
        print(json.dumps({'source_only_fields': {k: 'empty' if v in (None, '', [], {}) else 'populated' for k, v in s.items() if k not in names},
            'dev_only_fields': sorted(names - s.keys()),
            'source_populated_fields': sorted(k for k,v in s.items() if v not in (None, '', [], {})),
            'source_has_canonical_reverse_link': bool(p.execute('SELECT 1 FROM "Learner".learners WHERE enrolment_id=1649').fetchone()),
            'dev_target_exists': bool(d.execute('SELECT 1 FROM '+TABLE+' WHERE lower(btrim("Email"))=%s',[email]).fetchone())}, default=str))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def normalize(value):
    return json.loads(json.dumps(value, default=str))


def schema(db):
    return db.execute('''SELECT a.attname name,format_type(a.atttypid,a.atttypmod) type,
        a.attidentity identity,a.attnotnull required,pg_get_expr(d.adbin,d.adrelid) default_expr
        FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid='enrolment."Created_users"'::regclass AND a.attnum>0 AND NOT a.attisdropped
        ORDER BY a.attnum''').fetchall()


def trigger_contract(db):
    triggers = db.execute('''SELECT tgname,pg_get_triggerdef(oid) definition,pg_get_functiondef(tgfoid) function
        FROM pg_trigger WHERE tgrelid='enrolment."Created_users"'::regclass AND NOT tgisinternal ORDER BY tgname''').fetchall()
    expected = {prefix + operation for prefix in ('coach_activity_event_5_', 'coach_chart_event_21_')
        for operation in ('insert','update','delete')}
    if {t['tgname'] for t in triggers} != expected:
        raise RuntimeError('Unreviewed enrolment trigger')
    functions = db.execute('''SELECT n.nspname,p.proname,pg_get_functiondef(p.oid) definition
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE (n.nspname,p.proname) IN (('Learner','invalidate_coach_activity'),('Coach','invalidate_chart_inputs'))
        ORDER BY n.nspname,p.proname''').fetchall()
    rules = db.execute("SELECT * FROM pg_rules WHERE schemaname='enrolment' AND tablename='Created_users'").fetchall()
    if rules:
        raise RuntimeError('Unreviewed enrolment rule')
    return {'triggers': triggers, 'functions': functions}


def prepare(p, d, email):
    src = source(p, email)
    shape = schema(d)
    columns = {c['name']: c for c in shape}
    if columns['id']['identity'] != 'a':
        raise RuntimeError('Database-generated identity required')
    mapped = {'Programme','Cohort','Group','Start_date','End_date','Learner_start_date','Learner_end_date'}
    if set(src) - set(columns) != mapped:
        raise RuntimeError('Unreviewed source schema mapping')
    if set(columns) - set(src) != {'programme_id','cohort_id','group_id','start_date','end_date','learner_start_date','learner_end_date'}:
        raise RuntimeError('Unreviewed target schema mapping')
    relationships = d.execute('''SELECT p.programme_id,c.cohort_id,g.group_id
        FROM curriculum.programmes p JOIN curriculum.cohorts c USING(programme_id)
        JOIN curriculum.groups g ON g.cohort_id=c.cohort_id AND g.programme_id=p.programme_id
        WHERE lower(btrim(p.name))=lower(btrim(%s)) AND lower(btrim(c.cohort_name))=lower(btrim(%s))
        AND lower(btrim(g.group_name))=lower(btrim(%s))''', [src['Programme'],src['Cohort'],src['Group']]).fetchall()
    if len(relationships) != 1:
        raise RuntimeError('Canonical relationship is not unique')
    record = {k:v for k,v in src.items() if k in columns and k != 'id'}
    record.update(relationships[0])
    for old,new in [('Start_date','start_date'),('End_date','end_date'),
        ('Learner_start_date','learner_start_date'),('Learner_end_date','learner_end_date')]:
        record[new] = date.fromisoformat(src[old]).isoformat() if src[old] else None
    if record.get('Free_courses') is None:
        # Dev requires an empty assignment collection instead of legacy NULL.
        record['Free_courses'] = []
    if record.get('Employer_id') is not None:
        raise RuntimeError('Employer identity requires a separate reviewed mapping')
    if record.get('Learning_plan') is not None or record.get('Training_plan') is not None:
        raise RuntimeError('Source has an unsupported legacy plan')
    if d.execute('SELECT 1 FROM "Learner".learners WHERE uuid=%s OR lower(btrim(email))=%s', [record['uuid'],email]).fetchone():
        raise RuntimeError('Unexpected canonical learner identity')
    staff_query = 'SELECT to_jsonb(t) record FROM enrolment."Staff_users" t WHERE id=135 AND lower(btrim("Email"))=%s'
    ps,ds = p.execute(staff_query,[email]).fetchone(), d.execute(staff_query,[email]).fetchone()
    if not ps or not ds or any(ds['record'].get(k)!=v for k,v in ps['record'].items()):
        raise RuntimeError('Staff identity no longer matches')
    extra_staff=set(ds['record'])-set(ps['record'])
    if extra_staff != {'Canonical_staff_id'} or ds['record']['Canonical_staff_id'] is not None:
        raise RuntimeError('Unreviewed normalized staff identity')
    existing = d.execute('SELECT to_jsonb(t) record FROM '+TABLE+' t WHERE lower(btrim("Email"))=%s OR uuid=%s', [email,record['uuid']]).fetchall()
    if len(existing)>1:
        raise RuntimeError('Duplicate enrolment identity')
    existing_id = None
    if existing:
        found = dict(existing[0]['record'])
        existing_id = found.pop('id')
        if found != record or existing_id == 1649:
            raise RuntimeError('Existing enrolment differs; refusing overwrite')
    constraints = d.execute('''SELECT conname,pg_get_constraintdef(oid) definition,convalidated
        FROM pg_constraint WHERE conrelid='enrolment."Created_users"'::regclass ORDER BY conname''').fetchall()
    if not all(c['convalidated'] for c in constraints):
        raise RuntimeError('Unvalidated enrolment constraint')
    contract = trigger_contract(d)
    manifest = {'source':src,'record':record,'schema':shape,'constraints':constraints,'triggers':contract,'staff':ds}
    return record, columns, existing_id, digest(manifest), relationships[0]


def fingerprint(db, table, excluded_id=None):
    query = sql.SQL("SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) h FROM (SELECT md5(to_jsonb(t)::text) h FROM {} t{} ) s").format(
        sql.Identifier(*table), sql.SQL(' WHERE id<>%s') if excluded_id else sql.SQL(''))
    return db.execute(query, [excluded_id] if excluded_id else None).fetchone()


def protected(db, excluded_id=None):
    result = {}
    for table in [('enrolment','Created_users'),('enrolment','Staff_users'),('Learner','learners'),
        ('curriculum','module_hours_access'),('curriculum','programmes'),('curriculum','cohorts'),('curriculum','groups')]:
        result['.'.join(table)] = fingerprint(db, table, excluded_id if table[1]=='Created_users' else None)
    # Authentication secrets and sessions are never read or transferred.
    result['login.Login_accounts'] = db.execute('''SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) h FROM (
        SELECT md5(jsonb_build_array(id,"Subject_type","Subject_id","Email","Role","Is_active","Updated_at")::text) h
        FROM login."Login_accounts") a''').fetchone()
    return result


def counts(db):
    names = [('enrolment','Created_users'),('enrolment','Staff_users'),('login','Login_accounts'),
        ('curriculum','module_hours_access'),('Learner','learners'),('Learner','learner_progress_entries'),
        ('Learner','learning_reflection_submissions'),('Learner','learner_training_plan_modules'),
        ('Learner','learner_training_plan_weeks'),('Learner','learner_training_plan_components')]
    return {'.'.join(t):db.execute(sql.SQL('SELECT count(*) n FROM {}').format(sql.Identifier(*t))).fetchone()['n'] for t in names}


def writes(db):
    return db.execute('''SELECT schemaname,relname,n_tup_ins,n_tup_upd,n_tup_del FROM pg_stat_xact_user_tables
        WHERE n_tup_ins<>0 OR n_tup_upd<>0 OR n_tup_del<>0 ORDER BY schemaname,relname''').fetchall()


def validate_insert(db, new_id, record):
    actual = db.execute('SELECT to_jsonb(t) record FROM '+TABLE+' t WHERE id=%s',[new_id]).fetchone()['record']
    if actual != {'id':new_id,**record} or new_id == 1649:
        raise RuntimeError('Inserted fields differ')
    if db.execute('SELECT 1 FROM "Learner".learners WHERE enrolment_id=%s',[new_id]).fetchone():
        raise RuntimeError('Unexpected canonical ownership or trigger target')
    valid = db.execute('''SELECT count(*) n FROM enrolment."Created_users" u
        JOIN curriculum.programmes p ON p.programme_id=u.programme_id
        JOIN curriculum.cohorts c ON c.cohort_id=u.cohort_id AND c.programme_id=p.programme_id
        JOIN curriculum.groups g ON g.group_id=u.group_id AND g.cohort_id=c.cohort_id AND g.programme_id=p.programme_id
        WHERE u.id=%s AND u.learner_id IS NULL''',[new_id]).fetchone()['n']
    if valid != 1:
        raise RuntimeError('Canonical relationship integrity failed')


def restore(email, apply):
    folder = Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups' / 'account-restore-02'
    folder.mkdir(parents=True,exist_ok=True)
    receipt_path = folder / 'rehearsal.json'
    committed = False
    p,d = connect('production'),connect('development',write=True)
    try:
        if d.execute("SHOW track_counts").fetchone()['track_counts'] != 'on':
            raise RuntimeError('Transaction write accounting unavailable')
        if not d.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:
            raise RuntimeError('Another restoration is active')
        # Block concurrent enrolment changes and retain all enabled triggers.
        d.execute('LOCK TABLE enrolment."Created_users" IN SHARE ROW EXCLUSIVE MODE')
        d.execute('LOCK TABLE enrolment."Staff_users",curriculum.programmes,curriculum.cohorts,curriculum.groups,"Learner".learners IN SHARE MODE')
        record,columns,existing_id,manifest,relationships = prepare(p,d,email)
        if existing_id:
            validate_insert(d,existing_id,record)
            if writes(d):
                raise RuntimeError('Idempotent check wrote data')
            d.rollback()
            print(json.dumps({'status':'PASS','idempotent_noop':True,'enrolment_id':existing_id,'writes':0}))
            return
        if apply:
            receipt=json.loads(receipt_path.read_text())
            if receipt.get('status')!='PASS' or not receipt.get('rollback_verified') or receipt.get('manifest')!=manifest:
                raise RuntimeError('Matching verified rehearsal required')
        before=protected(d)
        before_counts=counts(d)
        if writes(d):
            raise RuntimeError('Unexpected writes before restoration')
        names=list(record)
        values=[Jsonb(record[k]) if columns[k]['type'] in ('json','jsonb') and record[k] is not None else record[k] for k in names]
        query=sql.SQL('INSERT INTO enrolment."Created_users" ({}) VALUES ({}) RETURNING id').format(
            sql.SQL(',').join(map(sql.Identifier,names)),sql.SQL(',').join(sql.Placeholder() for _ in names))
        new_id=d.execute(query,values).fetchone()['id']
        d.execute('SET CONSTRAINTS ALL IMMEDIATE')
        validate_insert(d,new_id,record)
        expected_writes=[{'schemaname':'enrolment','relname':'Created_users','n_tup_ins':1,'n_tup_upd':0,'n_tup_del':0}]
        actual_writes=writes(d)
        if actual_writes != expected_writes:
            raise RuntimeError('Unexpected table writes; rolling back')
        if protected(d,new_id)!=before:
            raise RuntimeError('Protected rows changed')
        after_counts=counts(d)
        expected_counts={**before_counts,'enrolment.Created_users':before_counts['enrolment.Created_users']+1}
        if after_counts!=expected_counts:
            raise RuntimeError('Unexpected row-count change')
        # Re-read Production in a fresh read-only snapshot before committing.
        p.rollback()
        p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        _,_,seen_id,fresh_manifest,_=prepare(p,d,email)
        if fresh_manifest!=manifest or seen_id!=new_id:
            raise RuntimeError('Source or mapping drift')
        if apply:
            d.commit()
            committed=True
        else:
            d.rollback()
        d.close()
        with connect('development') as verification:
            found=verification.execute('SELECT id FROM '+TABLE+' WHERE lower(btrim("Email"))=%s',[email]).fetchall()
            if found != ([{'id':new_id}] if apply else []):
                raise RuntimeError('Independent commit/rollback verification failed')
            if protected(verification,new_id if apply else None)!=before:
                raise RuntimeError('Independent protected-data verification failed')
            final_counts=counts(verification)
            if final_counts != (expected_counts if apply else before_counts):
                raise RuntimeError('Independent row-count verification failed')
            if apply:
                validate_insert(verification,new_id,record)
        result={'status':'PASS','phase':1,'committed':committed,'rollback_verified':not apply,
            'enrolment_id':new_id if apply else None,'rehearsal_generated_id':new_id if not apply else None,
            'manifest':manifest,'canonical_ids':relationships,'before_counts':before_counts,'after_counts':final_counts,
            'transaction_writes':actual_writes,'protected_fingerprints_unchanged':True,
            'foreign_keys_valid':True,'production_connection_read_only':True,'no_authentication_writes':True,
            'field_mapping':{'legacy_names':'canonical Dev IDs','legacy_dates':'normalized date columns','null_free_courses':'empty array'}}
        (folder / ('commit.json' if apply else 'rehearsal.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps(result),flush=True)
    except Exception as exc:
        (folder/'error.json').write_text(json.dumps({'status':'BLOCKED','committed':committed,'error_type':type(exc).__name__,
            'reason':str(exc) if type(exc) is RuntimeError else 'Database or prerequisite check failed; values suppressed'},indent=2),encoding='utf-8')
        raise
    finally:
        if not d.closed:
            d.rollback()
            d.close()
        p.rollback()
        p.close()


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--email',required=True)
    parser.add_argument('--inspect',action='store_true')
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    try:
        if args.inspect:
            inspect(args.email.strip().lower())
        else:
            restore(args.email.strip().lower(),args.apply)
    except Exception as exc:
        print(json.dumps({'status': 'BLOCKED', 'error_type': type(exc).__name__,
            'reason':str(exc) if type(exc) is RuntimeError else 'Database or prerequisite check failed; values suppressed'}))
        raise SystemExit(1)
