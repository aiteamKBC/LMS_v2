"""SELECT-only event/register lookup for the ten held Overall groups."""
import argparse
import json
from pathlib import Path
from collections import Counter
from psycopg import sql
from final_reconciliation_guard import connect,read,save,require


def main(folder):
    groups=read(folder/'ten-case-baseline.private.json')
    checkpoint=folder/'ten-case-register-investigation.private.json'
    out=read(checkpoint) if checkpoint.exists() else []
    for env in ('production','development'):
        db=connect(env)
        try:
            schema=[r for r in db.execute("SELECT table_schema,table_name,column_name FROM information_schema.columns WHERE table_schema IN ('Learner','Last_audit','Manual_audit','backup_20260911','public') AND table_name IN ('source_lms_attendance','learner_attendance','learner_attendance_details','Learner_learner_attendance_details','kbc_combined_attendance')")]
            existing={(r['table_schema'],r['table_name']) for r in schema}
            for g in groups:
                if any(r['environment']==env and r['case']==g['case'] for r in out):continue
                owner=db.execute('SELECT id,uuid::text,aptem_id,enrolment_id FROM ONLY "Learner".learners WHERE uuid=%s',[g['learner_uuid']]).fetchone()
                require(owner is not None,'Owner missing')
                journals=g['journal_event_records'];dates=sorted({j['activity_date'] for j in journals if j.get('activity_date')})
                result={'case':g['case'],'environment':env,'learner_uuid':g['learner_uuid'],'owner':owner,'dates':dates,'registers':{}}
                source_ids=[j['source_id'] for j in journals if j.get('source_id')]
                result['journal_sources']=[r['r'] for r in db.execute('SELECT to_jsonb(t) r FROM "Learner".learner_activity_sources t WHERE id=ANY(%s)',[source_ids])]
                for schema_name,table in [('Learner','source_lms_attendance'),('Last_audit','learner_attendance'),('Manual_audit','learner_attendance')]:
                    if (schema_name,table) not in existing:continue
                    result['registers'][schema_name+'.'+table]=[r['r'] for r in db.execute(sql.SQL('SELECT to_jsonb(t) r FROM {} t WHERE aptem_id::text=%s AND attendance_date::text=ANY(%s)').format(sql.Identifier(schema_name,table)),[str(owner['aptem_id']),dates])]
                for schema_name,table in [('Learner','learner_attendance_details'),('backup_20260911','Learner_learner_attendance_details')]:
                    if (schema_name,table) not in existing:continue
                    cols={r['column_name'] for r in schema if r['table_schema']==schema_name and r['table_name']==table}
                    if {'learner_profile_id','enrolment_id'}<=cols:
                        query='SELECT to_jsonb(t) r FROM {} t WHERE (learner_profile_id=%s OR enrolment_id=%s) AND session_date::text=ANY(%s)'
                        params=[owner['id'],owner['enrolment_id'],dates]
                    else:
                        require(env=='development' and schema_name=='Learner','Attendance identity requires investigation')
                        fk=db.execute("SELECT pg_get_constraintdef(oid) definition FROM pg_constraint WHERE conrelid='\"Learner\".learner_attendance_details'::regclass AND contype='f'").fetchall()
                        require(any('FOREIGN KEY (learner_id) REFERENCES "Learner".learners(id)' in x['definition'] for x in fk),'Canonical attendance owner not verified')
                        query='SELECT to_jsonb(t) r FROM {} t WHERE learner_id=%s AND session_date::text=ANY(%s)'
                        params=[owner['id'],dates]
                    result['registers'][schema_name+'.'+table]=[r['r'] for r in db.execute(sql.SQL(query).format(sql.Identifier(schema_name,table)),params)]
                if ('public','kbc_combined_attendance') in existing:
                    result['registers']['public.kbc_combined_attendance']=[r['r'] for r in db.execute('''SELECT to_jsonb(t) r FROM public.kbc_combined_attendance t
                        WHERE session_date::text=ANY(%s) AND (to_jsonb(aptem_ids) @> %s::jsonb OR to_jsonb(lms_profile_ids) @> %s::jsonb)''',[dates,json.dumps([int(owner['aptem_id'])]) if owner['aptem_id'] else '[-1]',json.dumps([owner['id']])])]
                out.append(result)
                save(folder,'ten-case-register-investigation.private.json',out)
            print(json.dumps({'stage':env+'_ten_case_registers','cases':10,'database_writes':False}),flush=True)
        finally:db.close()
    summary=[{'case':r['case'],'environment':r['environment'],'journal_sources':len(r['journal_sources']),'register_rows':{k:len(v) for k,v in r['registers'].items()}} for r in out]
    save(folder,'ten-case-register-summary.json',summary);print(json.dumps(summary),flush=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path)
    try:main(ap.parse_args().folder)
    except Exception as e:
        print(json.dumps({'status':'BLOCKED','error':type(e).__name__,'guard':str(e) if isinstance(e,RuntimeError) else None,'sqlstate':getattr(e,'sqlstate',None)}),flush=True)
        raise SystemExit(1)
