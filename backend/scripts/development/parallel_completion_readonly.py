"""Fresh SELECT-only evidence for the parallel completion reader correction.

Private captures stay in ignored .qa-tmp. No application startup, writes, or
external provider calls. Both endpoints are attested by inspect_source.connect.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / '.local/db04-e3-b-20261207'))
from inspect_source import connect

OUT = ROOT / 'backend/.qa-tmp/parallel-completion-20270102'
TARGETS = [191,269,270,267,279,307,311,313,316,680,153,337,340,360,367,405,176,446,183,258]


def capture(environment):
    OUT.mkdir(parents=True, exist_ok=True)
    db = connect(environment)
    try:
        owners = db.execute('SELECT id,enrolment_id,uuid::text,full_name FROM ONLY "Learner".learners ORDER BY id').fetchall()
        registers = db.execute('''SELECT l.enrolment_id,r.*,o.session_number,
            o.scheduled_start,o.scheduled_end,o.status occurrence_status,
            o.attendance_report_id current_report,s.status series_status,
            s.module_catalogue_id delivery_module
            FROM curriculum.live_session_learner_attendance r
            JOIN "Learner".learners l ON l.id=r.learner_profile_id
            JOIN curriculum.live_session_occurrences o ON o.id=r.occurrence_id
            JOIN curriculum.live_sessions s ON s.id=o.live_session_id
            WHERE l.enrolment_id=ANY(%s) ORDER BY l.enrolment_id,o.scheduled_start''', [TARGETS]).fetchall()
        guest_ids = sorted({r['parallel_source_occurrence_id'] for r in registers if r.get('parallel_source_occurrence_id')})
        guests = db.execute('''SELECT r.*,o.scheduled_start,o.scheduled_end,o.status occurrence_status,
            o.attendance_report_id current_report,s.module_catalogue_id delivery_module,s.status series_status
            FROM curriculum.live_session_occurrences o
            JOIN curriculum.live_sessions s ON s.id=o.live_session_id
            LEFT JOIN curriculum.live_session_learner_attendance r ON r.occurrence_id=o.id
            WHERE o.id=ANY(%s) AND r.learner_profile_id=ANY(%s)''',
            [guest_ids,sorted({r['learner_profile_id'] for r in registers})]).fetchall()
        raw = db.execute('''SELECT a.occurrence_id,a.total_attendance_seconds,l.id learner_profile_id,
            (SELECT count(*) FROM ONLY "Learner".learners x WHERE lower(trim(x.email))=lower(trim(a.email))) identity_matches
            FROM curriculum.live_session_attendance a
            JOIN "Learner".learners l ON lower(trim(l.email))=lower(trim(a.email))
            WHERE a.occurrence_id=ANY(%s) AND l.enrolment_id=ANY(%s)''',[guest_ids,TARGETS]).fetchall()
        qr_ids = sorted({r['qr_attendance_id'] for r in guests if r.get('qr_attendance_id')})
        qr = db.execute('SELECT * FROM curriculum.qr_attendance WHERE id=ANY(%s)',[qr_ids]).fetchall()
        links = db.execute('''SELECT * FROM curriculum.live_session_attendance_identity_links t
            WHERE to_jsonb(t)->>'occurrence_id'=ANY(%s)
               OR to_jsonb(t)->>'learner_profile_id'=ANY(%s)''',
            [guest_ids,[str(r['learner_profile_id']) for r in registers]]).fetchall()
        alias_raw=db.execute('''SELECT a.occurrence_id,a.total_attendance_seconds,x.learner_profile_id,
            x.module_catalogue_id,'saved_alias' identity_basis
            FROM curriculum.live_session_attendance a
            JOIN curriculum.live_sessions s ON s.id=(SELECT o.live_session_id FROM curriculum.live_session_occurrences o WHERE o.id=a.occurrence_id)
            JOIN curriculum.live_session_attendance_aliases x ON x.module_catalogue_id=s.module_catalogue_id
                AND lower(trim(x.alias_email))=lower(trim(a.email))
            WHERE a.occurrence_id=ANY(%s) AND x.learner_profile_id=ANY(%s)''',
            [guest_ids,sorted({r['learner_profile_id'] for r in registers})]).fetchall()
        components = db.execute('''SELECT c.id,c.module_catalogue_id,c.title,c.type,c.settings_json,
            w.week_number,w.title week_title,to_jsonb(c)->>'status' status,
            to_jsonb(c)->>'deleted_at' deleted_at,to_jsonb(c)->>'is_programme_deleted' is_programme_deleted
            FROM curriculum.components c JOIN curriculum.weeks w ON w.id=c.week_id
            WHERE c.module_catalogue_id=ANY(%s) AND lower(replace(c.type,'-','_'))='live_session' ''',
            [sorted({r['module_catalogue_id'] for r in registers})]).fetchall()
        result = dict(environment=environment,captured_at=datetime.now(timezone.utc).isoformat(),
                      owners=owners,registers=registers,guests=guests,raw=raw,qr=qr,
                      components=components,identity_links=links,alias_raw=alias_raw,read_only=True)
        (OUT / f'{environment}-evidence.private.json').write_text(json.dumps(result,default=str,indent=2),encoding='utf-8')
        print(json.dumps(dict(environment=environment,owners=len(owners),registers=len(registers),
                             parallel=sum(r.get('attendance_basis')=='parallel' for r in registers))))
    finally:
        db.rollback()
        db.close()


def validate_links():
    sys.path.insert(0,str(ROOT/'docs/audits'))
    from home_runtime_parity import bootstrap
    db,gateway,external,_ = bootstrap('development',None,neon_only=True,include_peer=False)
    from learner_api.alternative_recovery import equivalent_alternatives_by_occurrence
    from curriculum_api.attendance.infrastructure.membership_reads import assigned_module_ids_by_profile
    from curriculum_api.attendance.application.parallel_attendance_register import choose_originals
    evidence=json.loads((OUT/'development-evidence.private.json').read_text())
    rows=[r for r in evidence['registers'] if r.get('parallel_source_occurrence_id')]
    alternatives=equivalent_alternatives_by_occurrence({r['parallel_source_occurrence_id'] for r in rows})
    modules={r['module_catalogue_id'] for r in rows}|{r['parallel_source_module_id'] for r in rows}
    modules|={str(a['moduleCatalogueId']) for items in alternatives.values() for a in items}
    assignments=assigned_module_ids_by_profile({r['learner_profile_id'] for r in rows},modules)
    results=[]
    for r in rows:
        choices=choose_originals(alternatives.get(r['parallel_source_occurrence_id'],[]),
            assignments.get(r['learner_profile_id'],set()),r['parallel_source_module_id'])
        results.append(dict(enrolment_id=r['enrolment_id'],original=r['occurrence_id'],
            guest=r['parallel_source_occurrence_id'],canonical_mapping_valid=(r['occurrence_id'],r['module_catalogue_id']) in choices,
            choices=choices))
    (OUT/'canonical-mapping-validation.private.json').write_text(json.dumps(results,indent=2))
    print(json.dumps(dict(saved_links=len(results),canonical_mapping_valid=sum(r['canonical_mapping_valid'] for r in results),
                          gateway=dict(gateway.calls))))
    db.close()


def fingerprints(environment,phase):
    from psycopg import sql
    db=connect(environment)
    tables=db.execute('''SELECT table_schema,table_name FROM information_schema.tables
        WHERE table_type='BASE TABLE' AND (
            (table_schema='Learner' AND (table_name LIKE '%%signature%%' OR table_name LIKE '%%ksb%%'
                OR table_name IN ('learner_progress_entries','learning_reflection_submissions',
                    'manual_month_finalization_events','monthly_audit_signoffs','attendance_preferences')))
            OR (table_schema='curriculum' AND (table_name LIKE '%%ksb%%' OR table_name IN
                ('live_session_learner_attendance','live_session_attendance','qr_attendance','components','weeks')))
            OR (table_schema='Coach' AND table_name='coach_attendance_adjustment')
            OR (table_schema='Audit' AND table_name='monthly_audit_signoffs')) ORDER BY 1,2''').fetchall()
    result={}
    for table in tables:
        statement=sql.SQL("SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) hash FROM (SELECT md5(to_jsonb(t)::text) h FROM {} t) x").format(sql.Identifier(table['table_schema'],table['table_name']))
        result['.'.join(table.values())]=db.execute(statement).fetchone()
    (OUT/f'{environment}-protected-{phase}.json').write_text(json.dumps(dict(captured_at=datetime.now(timezone.utc).isoformat(),tables=result),indent=2))
    print(json.dumps(dict(environment=environment,phase=phase,protected_tables=len(result))))
    db.close()


if __name__ == '__main__':
    if sys.argv[1]=='validate': validate_links()
    elif len(sys.argv)>2: fingerprints(sys.argv[1],sys.argv[2])
    else: capture(sys.argv[1])
