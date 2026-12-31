"""Exact approved Dev correction. Default is a rollback-only rehearsal.

Private inputs and learner-level evidence stay in the supplied ignored handoff
directory. No production connection, migrations or trigger bypass. Only eligible
unsigned caches are regenerated from verified canonical projections.
"""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import subprocess
import re
import threading
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row, tuple_row

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from learner_api.ksb_domain import point_counts_sql, official_progress_relation
from learner_api.ksb_definition_links import assigned_definition_ids, attach_definition_ids

BRANCH = 'br-raspy-sky-abvs8lq9'
EXPECTED = (73331, 75097, 80669036)
ALLOWED_GROUPS = {'v10_definitions', 'standard_versions', 'all_monthly_targets',
                  'coach_chart_input_revision'}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def save_csv(path, rows):
    require(bool(rows), 'Refusing empty evidence')
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def normalized(rows):
    return [{k: '' if v is None else str(v) for k, v in r.items()} for r in rows]


def fingerprint_sql(query):
    # Materialize only the 32-character digest. The old flattened plan sorted
    # whole JSON-bearing rows and serialized/hashes each row twice.
    return f"""WITH hashed AS MATERIALIZED (SELECT md5(j::text) h FROM ({query}) q)
        SELECT count(*) row_count,coalesce(md5(string_agg(h,'' ORDER BY h)),md5('')) fingerprint
        FROM hashed"""


def batch_points_sql():
    return f'''WITH canonical AS MATERIALIZED (
        SELECT id,learner_id,accepted,free_course_ref,free_component_ref
        FROM "Learner".learner_progress_entries WHERE learner_id=ANY(%s) AND deleted_at IS NULL
    ), eligible AS MATERIALIZED (
        SELECT progress_id,ksb_code FROM {official_progress_relation(progress_relation='canonical')} k
        WHERE k.ksb_code IS NOT NULL
    ), links AS (
        SELECT DISTINCT p.learner_id,p.id,k.ksb_code,p.accepted
        FROM eligible k JOIN "Learner".learner_progress_entries p ON p.id=k.progress_id
    ) SELECT learner_id,count(*) total,count(*) FILTER(WHERE accepted IS TRUE) achieved
        FROM links GROUP BY learner_id ORDER BY learner_id'''


def connect():
    values = dict(os.environ)
    for line in (ROOT / 'backend/.env').read_text(encoding='utf-8-sig').splitlines():
        if '=' in line and not line.strip().startswith('#'):
            key, value = line.split('=', 1)
            values.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    db = psycopg.connect(values['NEW_ENDPOINT_URL'], row_factory=dict_row,
        connect_timeout=20, options='-c default_transaction_read_only=on',
        application_name='approved_ksb45_dev_correction')
    identity = db.execute("SELECT current_database() db,current_setting('neon.branch_id',true) branch,current_setting('transaction_read_only') ro").fetchone()
    require(identity == {'db': 'neondb', 'branch': BRANCH, 'ro': 'on'}, 'Wrong database target')
    db.rollback()
    return db


def application_digest():
    # HEAD identifies all tracked source bytes; the complete working/index diff
    # captures changes without rereading thousands of unchanged Windows files.
    digest=hashlib.sha256()
    digest.update(subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT))
    scope=['backend/learner_api','backend/curriculum_api','backend/coach_api','backend/old_otjh',
           'backend/config','backend/audit_api','backend/manual_audit_api','frontend/src','frontend/package.json']
    digest.update(subprocess.check_output(['git','diff','--binary','HEAD','--',*scope],cwd=ROOT))
    paths=subprocess.check_output(['git','ls-files','--others','--exclude-standard','-z','--',*scope],cwd=ROOT).decode().split('\0')
    for name in sorted(p for p in paths if p.endswith(('.py','.ts','.tsx'))):
        digest.update(name.encode())
        digest.update(hashlib.sha256((ROOT/name).read_bytes()).digest())
    return digest.hexdigest()


class VerificationBarrier:
    """Queue a read-compatible write barrier before releasing the writer locks."""
    def __init__(self,tables):
        self.tables=tables
        self.started=threading.Event()
        self.acquired=threading.Event()
        self.release=threading.Event()
        self.error=None
        self.pid=None
        self.thread=threading.Thread(target=self.run,daemon=True)

    def run(self):
        try:
            with connect() as db:
                db.execute('SET TRANSACTION READ WRITE')
                db.execute("SET LOCAL lock_timeout='20s'")
                db.execute("SET LOCAL statement_timeout='20s'")
                self.pid=db.execute('SELECT pg_backend_pid() pid').fetchone()['pid']
                self.started.set()
                db.execute('LOCK TABLE '+','.join(self.tables)+' IN SHARE MODE')
                self.acquired.set()
                while not self.release.wait(10):
                    db.execute('SELECT 1')
                db.rollback()
        except BaseException as error:
            self.error=error
            self.started.set()
            self.acquired.set()

    def queue(self,writer):
        self.thread.start()
        require(self.started.wait(20) and self.error is None,'Verification barrier did not start')
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            if self.error:
                raise self.error
            if writer.execute('SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=%s AND NOT granted) waiting',
                              [self.pid]).fetchone()['waiting']:
                return
            time.sleep(.05)
        raise RuntimeError('Verification barrier did not queue behind writer')

    def wait(self):
        require(self.acquired.wait(20) and self.error is None,'Verification write barrier failed')

    def close(self):
        self.release.set()
        if self.thread.ident is not None:
            self.thread.join(25)
        require(not self.thread.is_alive(),'Verification barrier did not release')
        if self.error:
            raise self.error


class Correction:
    def __init__(self, package):
        self.package = package.resolve()
        for line in (package / 'SHA256SUMS.txt').read_text().splitlines():
            digest, name = line.split(maxsplit=1)
            require(Path(name).name == name, 'Unsafe package filename')
            require(hashlib.sha256((package / name).read_bytes()).hexdigest() == digest,
                    'Handoff checksum mismatch')
        self.scope = read_csv(package / 'verified-45-scope.csv')
        self.ids = [int(r['learner_id']) for r in self.scope]
        require(len(self.ids) == len(set(self.ids)) == 45, 'Invalid learner scope')
        require(len({r['enrolment_id'] for r in self.scope}) == 45, 'Invalid enrolment scope')
        self.crosswalk = read_csv(package / 'verified-ST0845-v1-0-v1-1-crosswalk-71.csv')
        require(len(self.crosswalk) == len({r['ksb_code'] for r in self.crosswalk}) == 71,
                'Invalid catalogue scope')
        text = (package / '01-read-only-baseline.sql').read_text(encoding='utf-8-sig')
        self.learner_sql = text[text.index('WITH prog AS'):].split(';')[0]
        self.integrity_sql = text[text.index("SELECT 'learner_monthly_signatures'"):].split(';')[0]
        self.original = read_csv(package / 'fresh-dev-learner-baseline-20261231.csv')
        # The user-approved baseline includes the previous compensating
        # reversal. Its only learner-row difference was normal updated_at.
        restored_path=package/'final-independent-restored-learners.csv'
        if restored_path.exists():
            restored=read_csv(restored_path)
            require(len(restored)==45,'Incomplete restored baseline')
            for original,latest in zip(self.original,restored):
                require({k:v for k,v in original.items() if k!='learner_full_hash'} ==
                        {k:v for k,v in latest.items() if k!='learner_full_hash'},'Restored business baseline differs')
            self.original=restored
        self.original_integrity = read_csv(package / 'fresh-dev-integrity-30-20261231.csv')
        require({int(r['id']) for r in self.original} == set(self.ids), 'Baseline scope mismatch')
        self.original_extra=read_csv(package/'final-independent-restored-additional-integrity.csv')
        reconciled=package/'reconciled-baseline.json'
        if reconciled.exists():
            receipt=json.loads(reconciled.read_text())
            require(receipt['reconciliation'] in ('VERIFIED_CONCURRENT_PLANNED_HOURS_UPDATE','VERIFIED_CONCURRENT_DEV_UPDATES'),
                    'Unverified fresh baseline')
            for name,digest in receipt['files'].items():
                require(Path(name).name==name and hashlib.sha256((package/name).read_bytes()).hexdigest()==digest,
                        'Reconciled baseline artifact changed')
            prefix=receipt.get('baseline_prefix','fresh-reconciled')
            require(prefix in ('fresh-reconciled','fresh-reconciled-v2'),'Unknown baseline label')
            fresh=read_csv(package/f'{prefix}-learners.csv')
            require(fresh==self.original,'Fresh baseline changes target learners')
            new=read_csv(package/f'{prefix}-integrity.csv')
            extra=read_csv(package/f'{prefix}-additional-integrity.csv')
            differences={a['check_name'] for a,b in zip(self.original_integrity+self.original_extra,new+extra) if a!=b}
            explained={'other_learner_profiles','other_chart_revisions'}
            if receipt['reconciliation']=='VERIFIED_CONCURRENT_DEV_UPDATES':
                explained.add('other_months')
            require(differences==explained,'Unexplained baseline drift')
            self.original_integrity,self.original_extra=new,extra
        compensated=package/'compensated-baseline.json'
        if compensated.exists():
            receipt=json.loads(compensated.read_text())
            require(receipt['reason']=='VERIFIED_COMPLETE_COMPENSATION' and
                    receipt['source_baseline_sha256']==hashlib.sha256(reconciled.read_bytes()).hexdigest(),
                    'Compensation baseline is not bound to the reconciled baseline')
            names={f'fresh-compensated-{suffix}.csv' for suffix in ('learners','integrity','additional-integrity')}
            names.add('fresh-compensated-profiles.private.json')
            require(set(receipt['files'])==names,'Incomplete compensation baseline evidence')
            for name,digest in receipt['files'].items():
                require(hashlib.sha256((package/name).read_bytes()).hexdigest()==digest,
                        'Compensation baseline artifact changed')
            fresh=read_csv(package/'fresh-compensated-learners.csv')
            require(len(fresh)==45 and
                    [{k:v for k,v in r.items() if k!='learner_full_hash'} for r in fresh]==
                    [{k:v for k,v in r.items() if k!='learner_full_hash'} for r in self.original],
                    'Compensation changed learner business data')
            require(read_csv(package/'fresh-compensated-integrity.csv')==self.original_integrity and
                    read_csv(package/'fresh-compensated-additional-integrity.csv')==self.original_extra,
                    'Compensation did not restore all 35 fingerprints')
            old_profiles=json.loads((package/'fresh-reconciled-v2-records.private.json').read_text())['profiles']
            old_profiles={r['row']['id']:r['row'] for r in old_profiles if r['row']['id'] in self.ids}
            new_profiles=json.loads((package/'fresh-compensated-profiles.private.json').read_text())
            require(len(new_profiles)==45 and {r['row']['id'] for r in new_profiles}==set(self.ids),
                    'Compensation profile evidence incomplete')
            for entry in new_profiles:
                row=entry['row']
                require({k:v for k,v in row.items() if k!='updated_at'}==
                        {k:v for k,v in old_profiles[row['id']].items() if k!='updated_at'},
                        'Compensation altered a non-timestamp profile field')
            self.original=fresh

    def window_tables(self,db):
        # Source records used by the 35 checks and the canonical-hour readers.
        names=set(re.findall(r'(?:FROM|JOIN)\s+((?:"\w+"|\w+)\.(?:"[^"]+"|\w+))',
                             self.learner_sql+' '+self.integrity_sql,re.I))
        names={n for n in names if not n.startswith('information_schema.')}
        # Lock all tables in these canonical source schemas, including child
        # attendance/attempt tables read by the independent hour projections.
        rows=db.execute('''SELECT format('%%I.%%I',n.nspname,c.relname) name
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE c.relkind IN ('r','p') AND n.nspname=ANY(%s)
            ORDER BY n.nspname,c.relname''',[
                ['Learner','Coach','Audit','curriculum','enrolment','fetching_evidence']]).fetchall()
        names.update(r['name'] for r in rows)
        return sorted(names)

    def lock_window(self,db):
        tables=self.window_tables(db)
        db.execute('LOCK TABLE '+','.join(tables)+' IN SHARE ROW EXCLUSIVE MODE')
        print(f'Controlled Dev write window: {len(tables)} source tables locked; reads remain available',flush=True)
        return tables

    def snapshot(self, db):
        learners = db.execute(self.learner_sql).fetchall()
        integrity = db.execute(self.integrity_sql).fetchall()
        require(len(learners) == 45 and len(integrity) == 30, 'Incomplete snapshot')
        # Include every non-target ledger row and every progress entry, so the
        # previous restorations and pending populations are also protected.
        extra = []
        for name, query, params in (
            ('all_progress', 'SELECT to_jsonb(p) j FROM "Learner".learner_progress_entries p', []),
            ('other_ksb', 'SELECT to_jsonb(k) j FROM "Learner".ksb_learner_progress k JOIN "Learner".learner_progress_entries p ON p.id=k.progress_id WHERE NOT(p.learner_id=ANY(%s))', [self.ids]),
            ('other_months', 'SELECT to_jsonb(t) j FROM "Learner".learner_monthly_targets t WHERE NOT(t.learner_id=ANY(%s))', [self.ids]),
            ('all_journal', 'SELECT to_jsonb(t) j FROM "Learner".learner_journal_rows t', []),
            ('other_chart_revisions', 'SELECT to_jsonb(t) j FROM "Coach".chart_input_revision t WHERE NOT(t.learner_id=ANY(%s))', [self.ids]),
        ):
            started=time.monotonic()
            row = db.execute(fingerprint_sql(query), params).fetchone()
            print(f'Fingerprint {name}: {time.monotonic()-started:.3f}s; {row["row_count"]} rows',flush=True)
            extra.append({'check_name': name, **row})
        return learners, integrity, extra

    def check_baseline(self, snapshot):
        learners, integrity, extra = snapshot
        require(normalized(learners) == self.original, 'Learner baseline drift')
        require(normalized(integrity) == self.original_integrity, 'Integrity baseline drift')
        require(normalized(extra)==self.original_extra,
                'Additional integrity baseline drift')
        require(tuple(sum(int(r[k] or 0) for r in learners)
                      for k in ('achieved', 'total', 'accepted_seconds')) == EXPECTED, 'Aggregate drift')

    def write_evidence(self, label, snapshot):
        for suffix, rows in zip(('learners', 'integrity', 'additional-integrity'), snapshot):
            save_csv(self.package / f'{label}-{suffix}.csv', rows)

    def check_readers(self, db, learners):
        started=time.monotonic()
        counts={r['learner_id']:r for r in db.execute(batch_points_sql(),[self.ids])}
        for row in learners:
            facts=counts.get(row['id'],{'achieved':0,'total':0})
            require((facts['achieved'],facts['total'])
                    == (row['achieved'], row['total']), 'Canonical reader point mismatch')
        print(f'Canonical credit verification: 45/45; {time.monotonic()-started:.3f}s',flush=True)

    def apply(self, db):
        # Locks cover the precise learners and existing records. Catalogue lock
        # serializes this one-time import without creating duplicate definitions.
        db.execute('LOCK TABLE curriculum.ksb_standard_definitions, curriculum.ksb_standard_versions IN SHARE ROW EXCLUSIVE MODE')
        actual = db.execute('SELECT id,enrolment_id,standard_ref,standard_version,programme_id,start_date::text FROM "Learner".learners WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [self.ids]).fetchall()
        by_id = {int(r['learner_id']): r for r in self.scope}
        for row in actual:
            expected = by_id[row['id']]
            require((str(row['enrolment_id']),row['standard_ref'],row['standard_version'],row['programme_id'],row['start_date']) ==
                    (expected['enrolment_id'],'ST0845','1.1','PROG-PCP-L6',expected['verified_effective_start']), 'Exact scope changed')
        require(len(actual) == 45, 'Incomplete locked scope')
        require(db.execute("SELECT count(*) n FROM curriculum.ksb_standard_definitions WHERE standard_ref='ST0845' AND standard_version='1.0'").fetchone()['n'] == 0, 'Historical catalogue already exists')
        definitions = db.execute("SELECT id,ksb_code,ksb_type,ksb_description FROM curriculum.ksb_standard_definitions WHERE standard_ref='ST0845' AND standard_version='1.1' ORDER BY id").fetchall()
        expected_defs = {int(r['existing_dev_v11_definition_id']): r for r in self.crosswalk}
        require(len(definitions) == 71, 'Current catalogue changed')
        for row in definitions:
            expected = expected_defs.get(row['id'])
            require(expected and (row['ksb_code'], row['ksb_type'], row['ksb_description']) ==
                    (expected['ksb_code'], expected['ksb_type'], expected['description_from_existing_authorized_dev_catalogue']), 'Official equivalence changed')
        db.execute("INSERT INTO curriculum.ksb_standard_versions(standard_ref,standard_version) VALUES ('ST0845','1.0')")
        # Use the canonical positive ID sequence, never historical negative IDs.
        # Nullable ancillary metadata is left unset unless authoritative here.
        created = db.execute("""INSERT INTO curriculum.ksb_standard_definitions
            (source_url,standard_title,standard_ref,standard_version,ksb_code,ksb_type,ksb_description)
            SELECT 'https://skillsengland.education.gov.uk/apprenticeship-standards/st0845-v1-0',
                'Project controls professional','ST0845','1.0',ksb_code,ksb_type,ksb_description
            FROM curriculum.ksb_standard_definitions WHERE standard_ref='ST0845' AND standard_version='1.1'
            ORDER BY id RETURNING id,ksb_code""").fetchall()
        require(len(created) == 71 and all(r['id'] > 0 for r in created), 'Invalid catalogue insertion')
        changed = db.execute('''UPDATE "Learner".ksb_learner_progress k SET standard_ksb_id=n.id
            FROM "Learner".learner_progress_entries p,curriculum.ksb_standard_definitions old,
                 curriculum.ksb_standard_definitions n
            WHERE p.id=k.progress_id AND p.learner_id=ANY(%s)
              AND k.mapping_status='verified' AND NOT k.is_excluded AND p.deleted_at IS NULL
              AND coalesce(p.free_course_ref,'')='' AND coalesce(p.free_component_ref,'')=''
              AND old.id=k.standard_ksb_id AND old.standard_ref='ST0845' AND old.standard_version='1.1'
              AND n.standard_ref=old.standard_ref AND n.standard_version='1.0'
              AND n.ksb_code=old.ksb_code AND n.ksb_description=old.ksb_description AND n.ksb_type=old.ksb_type
              AND upper(trim(k.ksb_code))=upper(trim(old.ksb_code))''', [self.ids]).rowcount
        require(changed == 75097, 'Rebind count mismatch')
        changed = db.execute('UPDATE "Learner".learners SET standard_version=\'1.0\' WHERE id=ANY(%s) AND standard_ref=\'ST0845\' AND standard_version=\'1.1\'', [self.ids]).rowcount
        require(changed == 45, 'Repin count mismatch')
        return created

    def prepared_caches(self):
        plan=json.loads((self.package/'prepared-cache-plan.private.json').read_text())
        require({r['learner_id'] for r in plan['hours']}==set(self.ids),'Cache owner scope mismatch')
        require(len({r['id'] for r in plan['rows']})==len(plan['rows']),'Duplicate cache target')
        require(all(r['learner_id'] in self.ids for r in plan['rows']),'Foreign cache target')
        require(all(not r['summary'].get('valid_until') or
                    datetime.fromisoformat(r['summary']['valid_until'])>datetime.now(timezone.utc)
                    for r in plan['rows']),'Canonical cache plan expired')
        return plan

    def gate_digest(self):
        files=[Path(__file__),Path(__file__).with_name('ksb45_cache_diagnostic.py'),
            self.package/'prepared-cache-plan.private.json',self.package/'reconciled-baseline.json']
        if (self.package/'compensated-baseline.json').exists():
            files.append(self.package/'compensated-baseline.json')
        files.extend(ROOT/'backend/learner_api'/name for name in (
            'ksb_domain.py','ksb_definition_links.py','ksb_progress.py','journal_ksbs.py','monthly_actual_cache.py'))
        return hashlib.sha256(b''.join(p.read_bytes() for p in files)+application_digest().encode()).hexdigest()

    def check_regressions(self):
        gate=json.loads((self.package/'reconciled-regression-gate.json').read_text())
        require(gate['result']=='PASS' and gate['application_sha256']==application_digest(),
                'Regression gate missing or application changed during validation')

    def apply_prepared_caches(self,db):
        from learner_api.monthly_actual_policy import eligible
        plan=self.prepared_caches()
        changed=db.execute('''UPDATE "Learner".learner_monthly_targets t
            SET actual_seconds_total=x.seconds,actual_updated_at=x.computed_at,actual_summary=x.summary
            FROM jsonb_to_recordset(%s::jsonb) x(id bigint,learner_id bigint,report_month text,
                seconds bigint,computed_at timestamptz,summary jsonb)
            WHERE t.id=x.id AND t.learner_id=x.learner_id AND t.report_month=x.report_month
              AND '''+eligible('t')+'''
              AND (t.actual_seconds_total,t.actual_updated_at,t.actual_summary)
                  IS DISTINCT FROM (x.seconds,x.computed_at,x.summary)''',
            [json.dumps(plan['rows'])]).rowcount
        require(changed in (0,len(plan['rows'])),'Cache update scope/protection changed')
        return changed

    def check_caches(self,db):
        plan=self.prepared_caches()
        mismatches=db.execute('''SELECT count(*) n FROM
            jsonb_to_recordset(%s::jsonb) x(id bigint,learner_id bigint,report_month text,
                seconds bigint,computed_at timestamptz,summary jsonb)
            LEFT JOIN "Learner".learner_monthly_targets t ON t.id=x.id AND t.learner_id=x.learner_id
            WHERE t.id IS NULL OR t.report_month<>x.report_month OR
                (t.actual_seconds_total,t.actual_updated_at,t.actual_summary)
                IS DISTINCT FROM (x.seconds,x.computed_at,x.summary)''',[json.dumps(plan['rows'])]).fetchone()['n']
        require(mismatches==0,'Canonical cache payload mismatch')

    def check_changed(self, before, after, db):
        old, old_integrity, old_extra = before
        new, new_integrity, new_extra = after
        exceptions = {'standard_version','learner_full_hash','ledger_full_hash'}
        for a, b in zip(old, new):
            require(b['standard_version'] == '1.0', 'Wrong resulting version')
            require({k:v for k,v in a.items() if k not in exceptions} ==
                    {k:v for k,v in b.items() if k not in exceptions}, 'Per-learner conservation failed')
        for a, b in zip(old_integrity,new_integrity):
            require(a['check_name'] == b['check_name'], 'Integrity ordering changed')
            if a['check_name'] not in ALLOWED_GROUPS:
                require(a == b, 'Protected integrity group changed: ' + a['check_name'])
            elif a['check_name'] == 'v10_definitions':
                require(b['row_count'] == 71, 'Historical catalogue count mismatch')
            elif a['check_name'] == 'standard_versions':
                require(b['row_count'] == a['row_count'] + 1, 'Version registry count mismatch')
            else:
                require(a['row_count'] == b['row_count'], 'Cache population changed')
        require(old_extra == new_extra, 'Unaffected population changed')
        self.check_readers(db, new)
        # Real current catalogues and assignments: all 71 future authored codes
        # resolve to each historical learner without inserting test activities.
        items = [{'code':r['ksb_code'],'standardKsbId':int(r['existing_dev_v11_definition_id'])}
                 for r in self.crosswalk]
        with db.cursor(row_factory=tuple_row) as cursor:
            assignments = assigned_definition_ids(cursor,self.ids,items)
            historical = {r['ksb_code']:r['id'] for r in db.execute("SELECT id,ksb_code FROM curriculum.ksb_standard_definitions WHERE standard_ref='ST0845' AND standard_version='1.0'")}
            for learner in self.ids:
                linked = attach_definition_ids(items,learner,assignments)
                require(all(r['standard_ksb_id'] == historical[r['code']] for r in linked), 'Future credit resolution failed')
                require(attach_definition_ids(items,learner,assignments,existing=linked) == linked, 'Resolution not idempotent')
            controls = [r['id'] for r in db.execute('''SELECT id FROM "Learner".learners
                WHERE standard_ref='ST0845' AND standard_version='1.1'
                AND NOT(id=ANY(%s)) ORDER BY id''', [self.ids])]
            require(bool(controls), 'Missing unaffected current-version controls')
            historical_items = [{'code':code,'standardKsbId':ident} for code,ident in historical.items()]
            current_assignments = assigned_definition_ids(cursor,controls,historical_items)
            current_ids = {r['code']:r['standardKsbId'] for r in items}
            for learner in controls:
                linked = attach_definition_ids(historical_items,learner,current_assignments)
                require(all(r['standard_ksb_id'] == current_ids[r['code']] for r in linked),
                        'Unaffected current-version future credit resolution failed')
        require(db.execute('''SELECT count(*) n FROM "Learner".ksb_learner_progress k
            JOIN "Learner".learner_progress_entries p ON p.id=k.progress_id
            JOIN curriculum.ksb_standard_definitions d ON d.id=k.standard_ksb_id
            WHERE p.learner_id=ANY(%s) AND k.mapping_status='verified' AND NOT k.is_excluded
            AND p.deleted_at IS NULL AND coalesce(p.free_course_ref,'')=''
            AND coalesce(p.free_component_ref,'')='' AND d.standard_ref='ST0845'
            AND d.standard_version='1.1' AND upper(trim(k.ksb_code))=upper(trim(d.ksb_code))''',
            [self.ids]).fetchone()['n'] == 0, 'Repeated correction would still change eligible mappings')

    def backups(self, db):
        return {
            'months': db.execute('''SELECT learner_id,report_month,actual_seconds_total,
                actual_updated_at,actual_summary FROM "Learner".learner_monthly_targets
                WHERE learner_id=ANY(%s) ORDER BY learner_id,report_month''', [self.ids]).fetchall(),
            'chart': db.execute('SELECT * FROM "Coach".chart_input_revision WHERE learner_id=ANY(%s) ORDER BY learner_id', [self.ids]).fetchall(),
        }

    def compensate(self, before, after, created, backups):
        """Reverse the complete business correction, retaining normal audit triggers.

        A compensating learner update naturally receives a new updated_at.
        No signed data, source rows or history are rewritten or triggers bypassed.
        """
        with connect() as db:
            db.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE READ WRITE')
            db.execute("SET LOCAL lock_timeout='10s'")
            db.execute("SET LOCAL statement_timeout='60s'")
            self.lock_window(db)
            restored = self.reverse_in_transaction(db,before,after,created,backups)
            db.commit()
        with connect() as db:
            db.execute("SET LOCAL statement_timeout='120s'")
            require(self.snapshot(db) == restored, 'Independent compensation mismatch')

    def reverse_in_transaction(self, db, before, after, created, backups):
        db.execute('SELECT id FROM "Learner".learners WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [self.ids]).fetchall()
        current = self.snapshot(db)
        require(normalized(current[0]) == normalized(after[0]),
                'Learner or ledger changed concurrently; compensation requires review')
        for actual, expected in zip(normalized(current[1]), normalized(after[1])):
            require(actual['check_name'] == expected['check_name'], 'Integrity scope changed')
            if actual['check_name'] in {'all_monthly_targets', 'coach_chart_input_revision'}:
                # Normal post-commit cache refreshes may alter these two groups.
                # Protected targets and non-cache fields are checked separately.
                require(actual['row_count'] == expected['row_count'], 'Cache population changed')
            else:
                require(actual == expected, 'Protected state changed before compensation')
        require(normalized(current[2]) == normalized(after[2]), 'Unaffected state changed before compensation')
        changed = db.execute('''UPDATE "Learner".ksb_learner_progress k SET standard_ksb_id=old.id
            FROM "Learner".learner_progress_entries p,curriculum.ksb_standard_definitions new,
                 curriculum.ksb_standard_definitions old
            WHERE k.progress_id=p.id AND p.learner_id=ANY(%s) AND k.standard_ksb_id=new.id
              AND new.id=ANY(%s) AND old.standard_ref=new.standard_ref AND old.standard_version='1.1'
              AND old.ksb_code=new.ksb_code AND old.ksb_type=new.ksb_type
              AND old.ksb_description=new.ksb_description''', [self.ids,[r['id'] for r in created]]).rowcount
        require(changed == 75097, 'Compensation mapping count mismatch')
        require(db.execute('UPDATE "Learner".learners SET standard_version=\'1.1\' WHERE id=ANY(%s) AND standard_version=\'1.0\'', [self.ids]).rowcount == 45, 'Compensation pin count mismatch')
        # Restore only the three automatic cache fields, and only where
        # they changed. Protected targets were already verified unchanged.
        db.execute('''UPDATE "Learner".learner_monthly_targets t SET
            actual_seconds_total=x.actual_seconds_total,actual_updated_at=x.actual_updated_at,
            actual_summary=x.actual_summary
            FROM jsonb_to_recordset(%s::jsonb) x(learner_id bigint,report_month text,
                actual_seconds_total bigint,actual_updated_at timestamptz,actual_summary jsonb)
            WHERE t.learner_id=x.learner_id AND t.report_month=x.report_month
              AND (t.actual_seconds_total,t.actual_updated_at,t.actual_summary)
              IS DISTINCT FROM (x.actual_seconds_total,x.actual_updated_at,x.actual_summary)''',
            [json.dumps(backups['months'],default=str)])
        for row in backups['chart']:
            db.execute('UPDATE "Coach".chart_input_revision SET revision=%s WHERE learner_id=%s', [row['revision'],row['learner_id']])
        require(db.execute('DELETE FROM curriculum.ksb_standard_definitions WHERE id=ANY(%s)', [[r['id'] for r in created]]).rowcount == 71, 'Compensation catalogue count mismatch')
        require(db.execute("DELETE FROM curriculum.ksb_standard_versions WHERE standard_ref='ST0845' AND standard_version='1.0'").rowcount == 1, 'Compensation version count mismatch')
        restored = self.snapshot(db)
        require(all(normalized(a) == normalized(b) for a,b in zip(restored[1:],before[1:])), 'Compensation integrity mismatch')
        for a,b in zip(normalized(before[0]),normalized(restored[0])):
            require({k:v for k,v in a.items() if k != 'learner_full_hash'} ==
                    {k:v for k,v in b.items() if k != 'learner_full_hash'}, 'Compensation learner conservation mismatch')
        self.write_evidence('compensation',restored)
        return restored

    def execute(self):
        self.check_regressions()
        gate = json.loads((self.package / 'fresh-rehearsal-result.json').read_text())
        require(gate.get('rehearsal') == gate.get('independent_rollback') == 'PASS', 'Fresh rollback gate missing')
        require(gate.get('code_and_cache_plan_sha256')==self.gate_digest(),'Rehearsal code/cache plan changed')
        committed = False
        barrier=None
        try:
            with connect() as db:
                db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE')
                db.execute("SET LOCAL lock_timeout='10s'")
                db.execute("SET LOCAL statement_timeout='60s'")
                tables=self.lock_window(db)
                before = self.snapshot(db)
                self.check_baseline(before)
                backups = self.backups(db)
                (self.package / 'execution-cache-backups.private.json').write_text(json.dumps(backups,default=str,indent=2))
                self.write_evidence('execution-before',before)
                created = self.apply(db)
                require(self.apply_prepared_caches(db)==len(self.prepared_caches()['rows']),'Cache installation incomplete')
                require(self.apply_prepared_caches(db)==0,'Cache calculation is not idempotent')
                self.check_caches(db)
                after = self.snapshot(db)
                self.check_changed(before,after,db)
                self.write_evidence('execution-verified-before-commit',after)
                save_csv(self.package / 'execution-created-definitions.csv',created)
                barrier=VerificationBarrier(tables)
                barrier.queue(db)
                db.commit()
                committed = True
                barrier.wait()
            # New, independently target-verified connection, no shared session
            # state or application cache, and read-only throughout verification.
            with connect() as db:
                db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                db.execute("SET LOCAL statement_timeout='15s'")
                independent = self.snapshot(db)
                require(independent == after, 'Independent post-commit snapshot mismatch')
                self.check_changed(before,independent,db)
                self.check_caches(db)
                self.write_evidence('execution-independent-after',independent)
            with (ROOT/'backend/reports/historical-ksb-independent-hours.log').open('w') as log:
                checked=subprocess.run([sys.executable,str(Path(__file__).with_name('ksb45_cache_diagnostic.py')),
                    '--verify-plan'],stdout=log,stderr=subprocess.STDOUT)
            require(checked.returncode==0,'Independent canonical hour/cache verification failed')
            require(self.gate_digest()==gate['code_and_cache_plan_sha256'],'Code changed during execution verification')
            barrier.close()
            barrier=None
            comparison = []
            for a,b in zip(before[0],independent[0]):
                row = {'learner_id':a['id'],'enrolment_id':a['enrolment_id']}
                for field in ('standard_version','achieved','total','eligible_rows','accepted_seconds',
                              'explicit_weight_sum','null_weight_rows','completed_hours',
                              'progress_hash','ledger_nonpin_hash','ineligible_ledger_hash'):
                    row['before_'+field] = a[field]
                    row['after_'+field] = b[field]
                comparison.append(row)
            save_csv(self.package / '45-learners-before-after.csv',comparison)
            result = {**gate,'permanent_execution':'PASS','independent_post_execution':'PASS',
                      'idempotency':'No remaining eligible v1.1 rows; repeated future resolution unchanged',
                      'cache_recalculation':'Current canonical projections verified and installed only on eligible unsigned targets before commit',
                      'production_access':False}
            (self.package / 'final-execution-result.json').write_text(json.dumps(result,indent=2)+'\n')
            print(json.dumps(result))
        except BaseException:
            if barrier is not None:
                try:
                    barrier.close()
                except BaseException:
                    print('Verification barrier failed; complete compensation remains required',flush=True)
            if committed:
                self.compensate(before,after,created,backups)
            raise

    def rehearse(self):
        self.check_regressions()
        barrier=None
        with connect() as db:
            db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE')
            db.execute("SET LOCAL lock_timeout='10s'")
            db.execute("SET LOCAL statement_timeout='60s'")
            tables=self.lock_window(db)
            before = self.snapshot(db)
            self.check_baseline(before)
            self.check_readers(db,before[0])
            self.write_evidence('rehearsal-before',before)
            backups = self.backups(db)
            try:
                created = self.apply(db)
                require(self.apply_prepared_caches(db)==len(self.prepared_caches()['rows']),'Cache installation incomplete')
                require(self.apply_prepared_caches(db)==0,'Cache calculation is not idempotent')
                self.check_caches(db)
                after = self.snapshot(db)
                self.write_evidence('rehearsal-during',after)
                self.check_changed(before,after,db)
                self.reverse_in_transaction(db,before,after,created,backups)
                barrier=VerificationBarrier(tables)
                barrier.queue(db)
            except BaseException:
                db.rollback()
                if barrier is not None:
                    barrier.close()
                raise
            finally:
                db.rollback()
        try:
            barrier.wait()
            with connect() as db:
                db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                db.execute("SET LOCAL statement_timeout='15s'")
                restored = self.snapshot(db)
                self.write_evidence('rehearsal-independent-rollback',restored)
                require(restored == before, 'Independent rollback verification failed')
                self.check_baseline(restored)
        finally:
            if barrier is not None:
                barrier.close()
        result = {'rehearsal':'PASS','independent_rollback':'PASS','learners':45,
                  'mappings':75097,'achieved':73331,'total':75097,'accepted_seconds':80669036,
                  'integrity_checks':30,'additional_integrity_checks':5,
                  'code_and_cache_plan_sha256':self.gate_digest(),
                  'compensation_rehearsal':'PASS','permanent_execution':'NOT_RUN','sequence_note':'Normal positive IDs allocated; rollback may leave sequence gaps; no sequence reset.'}
        (self.package / 'fresh-rehearsal-result.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package',required=True,type=Path)
    parser.add_argument('--execute',action='store_true',help='Commit only after the approved regression and rollback gates')
    args = parser.parse_args()
    correction = Correction(args.package)
    correction.execute() if args.execute else correction.rehearse()
