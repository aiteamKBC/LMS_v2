"""Population attendance and protected fingerprints in the exported snapshot."""
from datetime import datetime,timezone
import json
import hashlib
import math
from pathlib import Path
import sys
from psycopg import sql
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'.local/db04-e3-b-20261207'))
from inspect_source import connect
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'

def main(environment):
    snapshot=json.loads((OUT/(environment+'-population-snapshot.private.json')).read_text())
    with connect(environment) as db:
        db.rollback()
        db.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
        db.execute(sql.SQL('SET TRANSACTION SNAPSHOT {}').format(sql.Literal(snapshot['snapshot'])))
        dev=json.loads((OUT/'development-evidence.private.json').read_text())
        prod=json.loads((OUT/'production-evidence.private.json').read_text())
        shared=sorted({o['uuid'] for o in dev['owners']} & {o['uuid'] for o in prod['owners']})
        assert len(shared)==539
        registers=db.execute('''SELECT l.uuid::text owner_uuid,r.occurrence_id,r.module_catalogue_id,
            r.attendance_status,r.attendance_basis,r.teams_attendance_status,r.attended_seconds,
            r.attendance_report_id,r.qr_attendance_id,r.parallel_source_occurrence_id,r.parallel_source_module_id,
            o.attendance_report_id current_report,o.scheduled_start,o.scheduled_end,o.status occurrence_status
            FROM curriculum.live_session_learner_attendance r JOIN "Learner".learners l ON l.id=r.learner_profile_id
            LEFT JOIN curriculum.live_session_occurrences o ON o.id=r.occurrence_id
            WHERE l.uuid::text=ANY(%s) ORDER BY l.uuid,r.occurrence_id,r.module_catalogue_id''',[shared]).fetchall()
        identities=db.execute('''SELECT uuid::text,id,enrolment_id FROM ONLY "Learner".learners WHERE uuid::text=ANY(%s)''',[shared]).fetchall()
        tables=db.execute('''SELECT table_schema,table_name FROM information_schema.tables
            WHERE table_type='BASE TABLE' AND (
              (table_schema='Learner' AND (table_name LIKE '%%signature%%' OR table_name LIKE '%%ksb%%'
                OR table_name IN ('learner_progress_entries','learning_reflection_submissions','manual_month_finalization_events','monthly_audit_signoffs','attendance_preferences')))
              OR (table_schema='curriculum' AND (table_name LIKE '%%ksb%%' OR table_name IN ('live_session_learner_attendance','live_session_attendance','qr_attendance','components','weeks')))
              OR (table_schema='Coach' AND table_name='coach_attendance_adjustment')
              OR (table_schema='Audit' AND table_name='monthly_audit_signoffs')) ORDER BY 1,2''').fetchall()
        fingerprints={}
        for table in tables:
            relation=sql.Identifier(table['table_schema'],table['table_name'])
            relation_name=relation.as_string(db)
            layout=db.execute('''SELECT pg_relation_size(%s::regclass) bytes,
                EXISTS(SELECT 1 FROM pg_inherits WHERE inhparent=%s::regclass) has_children''',[relation_name,relation_name]).fetchone()
            if layout['has_children']:raise RuntimeError('Inherited protected relation requires explicit child inventory')
            pages=math.ceil(layout['bytes']/8192)
            digest=hashlib.sha256();count=0
            for first in range(0,pages,128):
                query=sql.SQL('''SELECT md5(to_jsonb(t)::text) row_hash FROM {} t
                    WHERE t.ctid >= %s::tid AND t.ctid < %s::tid ORDER BY t.ctid''').format(relation)
                for row in db.execute(query,[f'({first},0)',f'({first+128},0)']):
                    digest.update(row['row_hash'].encode());count+=1
            name=table['table_schema']+'.'+table['table_name']
            fingerprints[name]=dict(n=count,hash=digest.hexdigest(),method='sha256 of row MD5s in physical tuple order; bounded page reads')
            print(json.dumps(dict(environment=environment,protected_table=name,rows=count)),flush=True)
        result=dict(environment=environment,snapshot=snapshot,read_only=True,population=539,
            identities=identities,registers=registers,protected_tables=fingerprints,
            captured_at=datetime.now(timezone.utc).isoformat())
        (OUT/(environment+'-population-registers.private.json')).write_text(json.dumps(result,default=str,indent=2))
        print(json.dumps(dict(environment=environment,population=539,registers=len(registers),protected_tables=len(fingerprints))))

if __name__=='__main__':main(sys.argv[1])
