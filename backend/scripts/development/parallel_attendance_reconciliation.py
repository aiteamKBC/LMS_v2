"""Dev-only parallel attendance investigation and bounded canonical repair.

No application startup hooks, external services, production connection or
progress/signature writes. The existing SELECT gateway supplies every Django
alias from one attested transaction. Only the two reviewed register UPDATEs
may pass the write gateway; its outer PostgreSQL transaction owns rollback.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import bootstrap

ORIGINALS = ('OCC-6CAFAA1335DA4A1EB571D49A06C48C69', 'OCC-3C4C1A0B0F0B4CAFA43F10ADFD11E871')
GUESTS = ('OCC-0B5EA50E394D4A18AD927ACAB6904171', 'OCC-774CB73AB0094A03A13F87E30B9FF4C0')
OWNER = 338
ENROLMENT = 468


def digest(value):
    return hashlib.sha256(json.dumps(value, default=str, sort_keys=True).encode()).hexdigest()


def runtime_fingerprint():
    files = [Path(__file__), ROOT/'docs/audits/home_runtime_parity.py',
        ROOT/'backend/curriculum_api/attendance/application/parallel_attendance_register.py']
    files.extend(ROOT/'backend/learner_api'/name for name in (
        'attendance.py','attendance_lectures.py','attendance_otjh.py','canonical_learning.py',
        'my_learning.py','monthly_logs.py','live_session_progress.py'))
    return {str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def folder(path):
    path = path.resolve()
    base = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not path.is_relative_to(base):
        raise ValueError('Private output folder required')
    path.mkdir(parents=True, exist_ok=True)
    principal = os.environ['USERDOMAIN'] + '\\' + os.environ['USERNAME']
    result = subprocess.run(['icacls', str(path), '/inheritance:r', '/grant:r',
        principal + ':(OI)(CI)F', '*S-1-5-18:(OI)(CI)F'], capture_output=True)
    if result.returncode:
        raise RuntimeError('Private ACL failed')
    return path


def dump(path, name, value):
    (path / name).write_text(json.dumps(value, default=str, indent=2), encoding='utf-8')


def attest(db):
    identity = db.execute("SELECT current_database() db,current_setting('neon.branch_id') branch").fetchone()
    if identity != {'db': 'neondb', 'branch': 'br-raspy-sky-abvs8lq9'}:
        raise RuntimeError('Dev identity mismatch')
    return identity


def register_rows(db):
    return db.execute('''SELECT r.*,o.session_number,o.scheduled_start,o.scheduled_end,
        (o.scheduled_start AT TIME ZONE 'Europe/London')::date session_date,
        o.status occurrence_status,s.status session_status
        FROM curriculum.live_session_learner_attendance r
        JOIN curriculum.live_session_occurrences o ON o.id=r.occurrence_id
        JOIN curriculum.live_sessions s ON s.id=o.live_session_id''').fetchall()


def audit(db, gateway, path):
    from learner_api.alternative_recovery import completed_alternatives_by_occurrence
    from learner_api.attendance_assignments import assigned_module_ids
    from learner_api.parallel_attendance import apply_parallel_attendance
    from learner_api.teams_attendance import fetch_verified_teams_attendance_rows
    from learner_api.models import EnrolmentUser
    from learner_api import attendance_otjh, canonical_learning
    owners = db.execute('SELECT id,enrolment_id FROM ONLY "Learner".learners ORDER BY id').fetchall()
    rows = register_rows(db)
    by_owner = defaultdict(list)
    for row in rows:
        by_owner[row['learner_profile_id']].append(dict(row, source='microsoft-teams', session_id=row['occurrence_id']))
    alternatives = completed_alternatives_by_occurrence({r['occurrence_id'] for r in rows if r['attendance_status'] != 'present'})
    targets = {str(a['id']) for values in alternatives.values() for a in values}
    # Only owners with actual guest evidence need the more expensive service
    # evaluation. Everyone else remains represented in the population result.
    raw = db.execute('''SELECT DISTINCT l.id FROM curriculum.live_session_attendance a
        JOIN "Learner".learners l ON lower(trim(l.email))=lower(trim(a.email))
        WHERE a.occurrence_id=ANY(%s) AND a.total_attendance_seconds>180''', [sorted(targets)]).fetchall()
    candidates = {r['id'] for r in raw}
    sources = EnrolmentUser.all_learners.only('id', 'email').in_bulk([o['enrolment_id'] for o in owners if o['id'] in candidates])
    report = []
    for index, owner in enumerate(owners):
        found = []
        if owner['id'] in candidates and owner['enrolment_id'] in sources:
            source = sources[owner['enrolment_id']]
            assigned = assigned_module_ids(source)
            projected = apply_parallel_attendance(by_owner[owner['id']], source, alternatives=alternatives, assigned=assigned)
            found = [r for r in projected if r.get('attendance_basis') == 'parallel_delivery']
        report.append({'learner_id': owner['id'], 'missing_register_recoveries': len(found),
            'recoveries': [{k: r.get(k) for k in ('occurrence_id', 'module_catalogue_id', 'recovery_occurrence_id')} for r in found]})
        if (index + 1) % 50 == 0:
            print(json.dumps({'audited': index + 1, 'recovery_candidates': sum(r['missing_register_recoveries'] for r in report)}), flush=True)
    # Quantify each candidate through the canonical allocation calculation,
    # without writing any register or progress record.
    for item in report:
        if not item['recoveries']:
            continue
        owner = next(o for o in owners if o['id'] == item['learner_id'])
        facts = attendance_otjh.read_bulk([owner], canonical_learning.query)[owner['id']]
        item['existing_credit_delta_seconds'] = attendance_otjh.aggregate_delta(facts, [])
    summary = {'learners_audited': len(owners), 'learners_with_missing_links': sum(bool(r['recoveries']) for r in report),
        'missing_links': sum(r['missing_register_recoveries'] for r in report),
        'database_writes': 0, 'blocked_nonread': gateway.calls['blocked_nonread'],
        'scope': 'All current Dev learners; verified parallel recoveries absent from resolved register',
        'candidate_counts_are_not_authorization_to_correct': True}
    dump(path, 'population.private.json', report)
    dump(path, 'audit-summary.json', summary)
    print(json.dumps(summary), flush=True)


def surfaces(db, gateway):
    from django.core.cache import cache
    from learner_api import canonical_learning as canonical, my_learning, monthly_logs, attendance_otjh
    from learner_api.models import EnrolmentUser
    from learner_api.lecture_attendance_source import lecture_register
    from learner_api.journal_sources import learner_journal_reads
    cache.clear()
    gateway.cache.clear()
    gateway.cache_bytes = 0
    source = EnrolmentUser.all_learners.only(*my_learning.SOURCE_FIELDS).get(pk=ENROLMENT)
    owner = canonical.require_profile(ENROLMENT)
    if owner['id'] != OWNER:
        raise RuntimeError('Owner bridge changed')
    with learner_journal_reads():
        facts = attendance_otjh.read_bulk([owner], canonical.query)[OWNER]
        entries = canonical.entries_for(owner, lineage_only=True, monthly_summary=True)
        catalogue = my_learning.read_catalogue(source, 'apprenticeship', owner)
        rows = canonical.rows_for(owner, entries)
        learner = {'id': ENROLMENT, 'aptem_id': owner.get('aptem_id'), 'name': owner['name'],
            'programme': owner.get('programme') or '', '_profile': owner, '_canonical_profile': owner, '_view_as': True}
        monthly = monthly_logs.summary_data(learner, include_open=True)
        attendance = lecture_register(source)
        module_id = db.execute('SELECT module_catalogue_id FROM curriculum.live_session_learner_attendance WHERE learner_profile_id=%s AND occurrence_id=%s', [OWNER, ORIGINALS[0]]).fetchone()['module_catalogue_id']
        card = next(card for card in catalogue['modules'] if card['id'].removeprefix('current:') == module_id)
        detail = my_learning.read_module(source, 'apprenticeship', owner, card['id'])
        return {'catalogue_otjh': catalogue['otjh'], 'module_card': card, 'module_detail': detail,
            'monthly_summary': monthly, 'monthly_rows': rows,
            'canonical_seconds': sum(canonical.recorded_seconds(r) for r in entries if canonical.counts_as_actual(r)),
            'attendance_credit_seconds': attendance_otjh.aggregate_delta(facts, []),
            'target_attendance': [{k:r.get(k) for k in ('occurrence_id','attendance_status','raw_attendance_status',
                'effective_attendance_status','final_outcome','catchup_completed','attendance_basis','recovery_occurrence_id')}
                for r in attendance if r.get('occurrence_id') in ORIGINALS]}


def preserved(db):
    """Fingerprint persisted history; derived caches are checked separately."""
    from psycopg import sql
    tables = db.execute('''SELECT table_schema,table_name FROM information_schema.tables
        WHERE table_type='BASE TABLE' AND (
          (table_schema='Learner' AND (table_name LIKE '%%progress%%' OR table_name LIKE '%%ksb%%'
             OR table_name LIKE '%%signature%%' OR table_name LIKE '%%training_plan%%'
             OR table_name IN ('learners','manual_month_finalization_events','monthly_audit_signoffs')))
          OR (table_schema='Audit' AND table_name='monthly_audit_signoffs')
          OR (table_schema='curriculum' AND table_name IN ('live_session_attendance','live_session_occurrences','components'))
          OR (table_schema='Coach' AND table_name='coach_attendance_adjustment'))
        ORDER BY table_schema,table_name''').fetchall()
    result = {}
    for table in tables:
        relation = sql.Identifier(table['table_schema'], table['table_name'])
        statement = sql.SQL('SELECT count(*) n,md5(string_agg(h,\'\' ORDER BY h)) hash FROM (SELECT md5(to_jsonb(t)::text) h FROM {} t) x').format(relation)
        result['.'.join(table.values())] = db.execute(statement).fetchone()
    result['other_registers'] = db.execute('''SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) hash
        FROM (SELECT md5(to_jsonb(t)::text) h FROM curriculum.live_session_learner_attendance t
        WHERE NOT (learner_profile_id=%s AND occurrence_id=ANY(%s))) x''', [OWNER, list(ORIGINALS)]).fetchone()
    # Ignore only this learner's disposable current-summary cache fields.
    result['monthly_targets'] = db.execute('''SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) hash FROM (
        SELECT md5((CASE WHEN learner_id=%s THEN to_jsonb(t)-ARRAY['actual_seconds_total','actual_updated_at','actual_summary']
            ELSE to_jsonb(t) END)::text) h FROM "Learner".learner_monthly_targets t) x''', [OWNER]).fetchone()
    result['other_chart_revisions'] = db.execute('''SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) hash FROM (
        SELECT md5(to_jsonb(t)::text) h FROM "Coach".chart_input_revision t WHERE learner_id<>%s) x''',[OWNER]).fetchone()
    return result


def derived_state(db):
    return {
        'targets': db.execute('SELECT * FROM "Learner".learner_monthly_targets WHERE learner_id=%s ORDER BY id',[OWNER]).fetchall(),
        'chart': db.execute('SELECT * FROM "Coach".chart_input_revision WHERE learner_id=%s',[OWNER]).fetchall()}


def review_audit(db, gateway, path):
    """Price candidate recoveries with the real allocation policy, read-only."""
    from learner_api import canonical_learning, attendance_otjh
    report = json.loads((path / 'population.private.json').read_text())
    for item in report:
        if not item['recoveries']:
            continue
        ids = [r['occurrence_id'] for r in item['recoveries']]
        owner = {'id':item['learner_id']}
        original = attendance_otjh.read_bulk([owner], canonical_learning.query)[owner['id']]
        def preview(sql, params):
            records = canonical_learning.query(sql, params)
            return [dict(r,attendance_status='present') if r.get('row_kind')=='lecture'
                    and r.get('occurrence_id') in ids else r for r in records]
        projected = attendance_otjh.read_bulk([owner], preview)[owner['id']]
        item['candidate_delta_seconds'] = attendance_otjh.aggregate_delta(projected,[])-attendance_otjh.aggregate_delta(original,[])
        item['coach_decisions'] = db.execute('''SELECT source_id,status,is_deleted FROM "Coach".coach_attendance_adjustment
            WHERE learner_id=%s AND source='microsoft-teams' AND source_id=ANY(%s)''',[owner['id'],ids]).fetchall()
        item['blocked_by_negative_decision'] = any(r['is_deleted'] or r['status'] not in ('','present',None) for r in item['coach_decisions'])
    dump(path,'population-reviewed.private.json',report)
    summary=json.loads((path/'audit-summary.json').read_text())
    summary.update(candidate_delta_seconds=sum(r.get('candidate_delta_seconds',0) for r in report),
        learners_blocked_by_negative_decision=sum(r.get('blocked_by_negative_decision',False) for r in report),
        other_learners_modified=0)
    dump(path,'audit-summary.json',summary)
    print(json.dumps(summary),flush=True)


def repair(db, gateway, path, mode):
    from curriculum_api.attendance.application.parallel_attendance_register import reconcile_parallel_attendance
    from psycopg.rows import tuple_row
    if mode == 'apply':
        receipt = json.loads((path / 'rehearse-summary.json').read_text())
        if not receipt.get('rollback_verified') or receipt.get('delta_seconds') != 18000:
            raise RuntimeError('Successful rollback rehearsal required')
        if receipt.get('runtime_fingerprint') != runtime_fingerprint():
            raise RuntimeError('Runtime changed since rollback rehearsal')
    db.rollback()
    db.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE READ WRITE')
    attest(db)
    db.execute("SET LOCAL lock_timeout='10s'")
    db.execute("SET LOCAL statement_timeout='120s'")
    before_rows = db.execute('''SELECT * FROM curriculum.live_session_learner_attendance
        WHERE learner_profile_id=%s AND occurrence_id=ANY(%s) ORDER BY occurrence_id FOR UPDATE''', [OWNER,list(ORIGINALS)]).fetchall()
    if len(before_rows) != 2:
        raise RuntimeError('Expected exactly two existing originals')
    if mode == 'apply' and digest(before_rows) != digest(json.loads((path/'rehearse-before.private.json').read_text())['register']):
        raise RuntimeError('Register changed since rollback rehearsal')
    verified = db.execute('''SELECT o.id,a.total_attendance_seconds FROM curriculum.live_session_occurrences o
        JOIN curriculum.live_session_attendance a ON a.occurrence_id=o.id
        JOIN "Learner".learners l ON lower(trim(l.email))=lower(trim(a.email))
        WHERE l.id=%s AND l.enrolment_id=%s AND o.id=ANY(%s) AND coalesce(o.attendance_report_id,'')<>''
        ORDER BY o.scheduled_start''', [OWNER,ENROLMENT,list(GUESTS)]).fetchall()
    if [(r['id'],r['total_attendance_seconds']) for r in verified] != list(zip(GUESTS,(7226,7336))):
        raise RuntimeError('Verified evidence changed')
    before_protected = preserved(db)
    before_derived = derived_state(db)
    before = surfaces(db, gateway)
    dump(path, mode+'-before.private.json', {'register':before_rows,'surfaces':before,'protected':before_protected,'derived':before_derived})
    allowed_ids = {r['id'] for r in before_rows}
    original_execute = gateway.execute
    updates = []
    def execute(sql, params=None):
        statement = str(sql)
        if statement.lstrip().upper().startswith('UPDATE '):
            if not statement.startswith('UPDATE "curriculum"."live_session_learner_attendance" SET ') or params[-1] not in allowed_ids:
                raise RuntimeError('Write outside reviewed register scope')
            updates.append(params[-1])
            gateway.cache.clear()
            gateway.cache_bytes = 0
        else:
            from runtime_sql_guard import require_read
            # The canonical writer locks its owner/register SELECTs. Validate
            # the read after removing only that terminal locking clause.
            import re
            require_read(re.sub(r'\s+FOR UPDATE\s*$', '', statement, flags=re.I))
            if not re.search(r'\s+FOR UPDATE\s*$', statement, flags=re.I):
                return original_execute(statement, params)
        with db.cursor(row_factory=tuple_row) as cursor:
            cursor.execute(statement, params)
            if cursor.description is None:
                if cursor.rowcount != 1:
                    raise RuntimeError('Expected one updated register row')
                return {'rows': [], 'description': [], 'rowcount':cursor.rowcount}
            description = [tuple(d) for d in cursor.description]
            json_columns = {i for i,d in enumerate(description) if d[1] in (114,3802)}
            rows = [tuple(json.dumps(v) if i in json_columns and isinstance(v,(dict,list,bool,int,float)) else v
                          for i,v in enumerate(row)) for row in cursor.fetchall()]
            return {'rows':rows,'description':description}
    gateway.execute = execute
    # The read-only gateway normally derives rowcount from SELECT rows. ORM
    # UPDATE must receive PostgreSQL's actual affected-row count instead.
    from runtime_gateway import Cursor
    from django.db import connections
    class WriteCursor(Cursor):
        def execute(self, sql, params=None):
            result = self.gateway.execute(sql, params)
            self.rows = result['rows']
            self.description = result['description']
            self.position = 0
            self.rowcount = result.get('rowcount', len(self.rows))
            return self
    cursor_factories = {}
    for alias in connections:
        connection = connections[alias]
        cursor_factories[alias] = connection.cursor, connection.chunked_cursor
        connection.cursor = lambda *a, _db=connection, **kw: WriteCursor(gateway, _db)
        connection.chunked_cursor = connection.cursor
    try:
        changed = reconcile_parallel_attendance(GUESTS, database='enrolment', learner_profile_ids=[OWNER])
        repeated = reconcile_parallel_attendance(GUESTS, database='enrolment', learner_profile_ids=[OWNER])
        if changed != 2 or repeated != 0 or len(updates) != 2:
            raise RuntimeError('Correction must change two rows exactly once')
        after = surfaces(db, gateway)
        after_rows = db.execute('''SELECT * FROM curriculum.live_session_learner_attendance
            WHERE learner_profile_id=%s AND occurrence_id=ANY(%s) ORDER BY occurrence_id''', [OWNER,list(ORIGINALS)]).fetchall()
        dump(path,mode+'-candidate.private.json',{'register':after_rows,'surfaces':after})
        allowed = {'attendance_status','attendance_basis','parallel_source_occurrence_id','parallel_source_module_id',
                   'parallel_previous_status','parallel_previous_basis','updated_at'}
        if any({k:v for k,v in a.items() if k not in allowed} != {k:v for k,v in b.items() if k not in allowed}
               for a,b in zip(before_rows,after_rows)):
            raise RuntimeError('Raw register evidence changed')
        if preserved(db) != before_protected:
            raise RuntimeError('Protected state changed')
        delta = after['canonical_seconds']-before['canonical_seconds']
        if delta != 18000 or round(after['catalogue_otjh']['actual']-before['catalogue_otjh']['actual'],6) != 5:
            raise RuntimeError('Canonical and My Learning totals must increase exactly five hours')
        # These two positive coach decisions already supply both card credits.
        # Canonical reconciliation closes the total/log gap, never adds them a
        # second time to the module card or its component progress.
        manual = lambda state: [r for r in state['module_detail']['detail']['componentProgress']
                                if r.get('timeTrackingSource')=='manual_attendance']
        if (after['module_card']['actualHours'] != before['module_card']['actualHours']
                or len(manual(before)) != 2 or manual(before) != manual(after)
                or any(r['reportedTime']!='150 minutes' for r in manual(before))):
            raise RuntimeError('Existing module recovery credit must remain exactly once')
        if after['module_card']['ksbProgress'] != before['module_card']['ksbProgress']:
            raise RuntimeError('Module KSB projection changed')
        if round(after['monthly_summary']['training_plan_totals']['accepted_hours']-
                 before['monthly_summary']['training_plan_totals']['accepted_hours'],6) != 5:
            raise RuntimeError('Monthly Logs summary must increase exactly five hours')
        row_total = lambda state: sum(float(r['actual_hours'] or 0) for r in state['monthly_rows'] if r['accepted'])
        if round(row_total(after)-row_total(before),6) != 5:
            raise RuntimeError('Monthly Logs rows must increase exactly five hours')
        if len(after['target_attendance']) != 2 or any(r['raw_attendance_status']!='absent' or
                r['final_outcome']!='made_up' or not r['catchup_completed'] for r in after['target_attendance']):
            raise RuntimeError('Covered Missed classification changed')
        dump(path,mode+'-after.private.json',{'register':after_rows,'surfaces':after,'protected':before_protected})
        if mode == 'apply':
            db.commit()
        else:
            db.rollback()
    finally:
        gateway.execute = original_execute
        for alias, (cursor, chunked) in cursor_factories.items():
            connections[alias].cursor, connections[alias].chunked_cursor = cursor, chunked
    db.rollback()
    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
    actual = db.execute('''SELECT * FROM curriculum.live_session_learner_attendance
        WHERE learner_profile_id=%s AND occurrence_id=ANY(%s) ORDER BY occurrence_id''',[OWNER,list(ORIGINALS)]).fetchall()
    if actual != (after_rows if mode=='apply' else before_rows) or preserved(db) != before_protected:
        raise RuntimeError('Independent readback failed')
    if mode == 'rehearse' and derived_state(db) != before_derived:
        raise RuntimeError('Trigger effects did not roll back')
    summary = {'mode':mode,'delta_seconds':delta,'register_rows_changed':changed,'repeat_changed':repeated,
        'rollback_verified':mode=='rehearse','committed':mode=='apply','protected_state_unchanged':True,
        'raw_teams_unchanged':True,'covered_missed_preserved':True,'independent_readback':True,
        'module_existing_credit_preserved':True,'runtime_fingerprint':runtime_fingerprint()}
    dump(path,mode+'-summary.json',summary)
    print(json.dumps(summary),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['audit', 'review-audit', 'snapshot', 'rehearse', 'apply'])
    parser.add_argument('--folder', type=Path, required=True)
    args = parser.parse_args()
    path = folder(args.folder)
    db, gateway, _, _ = bootstrap('development', 'HEAD', neon_only=True, include_peer=False)
    try:
        attest(db)
        if args.mode == 'audit':
            audit(db, gateway, path)
        elif args.mode == 'review-audit':
            review_audit(db,gateway,path)
        elif args.mode == 'snapshot':
            result = surfaces(db, gateway)
            dump(path,'snapshot.private.json',result)
            print(json.dumps({'canonical_seconds':result['canonical_seconds'],'my_learning':result['catalogue_otjh'],
                             'module_hours':result['module_card'].get('hours'),'attendance':result['target_attendance']}))
        else:
            repair(db,gateway,path,args.mode)
    finally:
        db.rollback()
        db.close()


if __name__ == '__main__':
    main()
