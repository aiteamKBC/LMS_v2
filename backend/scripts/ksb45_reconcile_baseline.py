"""Verify the documented concurrent Dev change and capture a locked baseline."""
import hashlib
import json
import os
from pathlib import Path

from ksb45_dev_correction import Correction, connect, fingerprint_sql, normalized, read_csv, require

ROOT=Path(__file__).resolve().parents[2]
PACKAGE=ROOT/'backend/.qa-tmp/ksb45-handoff'
SOURCE='rollout-2026-12-31T11-06-53-01a2cb5a-290b-73f1-8463-1060a8cae0f1.jsonl'


def main():
    require(not (PACKAGE/'reconciled-baseline.json').exists(),'Fresh baseline already captured')
    correction=Correction(PACKAGE)
    source=Path(os.environ['USERPROFILE'])/'.codex/sessions/2026/12/31'/SOURCE
    # Only user messages and public tool calls/results; never private reasoning.
    public=[]
    for line in source.open(encoding='utf-8'):
        item=json.loads(line)
        payload=item.get('payload',{})
        if item.get('type')!='response_item' or not ('2026-12-31T09:12:00'<=item['timestamp']<'2026-12-31T09:13:42'):
            continue
        if payload.get('type')=='message' and payload.get('role')=='user':
            public.append({'timestamp':item['timestamp'],'type':'user','content':payload['content']})
        elif payload.get('type') in ('custom_tool_call','custom_tool_call_output'):
            public.append({'timestamp':item['timestamp'],'type':payload['type'],
                'call_id':payload.get('call_id'),'input':payload.get('input'),'output':payload.get('output')})
    evidence=json.dumps(public,ensure_ascii=True)
    require('planned_hours IS NULL' in evidence and 'other_profile_fields_preserved' in evidence
            and 'independent_readback' in evidence and 'committed' in evidence,'Concurrent receipt incomplete')
    (PACKAGE/'concurrent-write-receipt.private.json').write_text(json.dumps(public,indent=2))
    candidate=json.loads((PACKAGE/'unaffected-profile-drift-candidates.private.json').read_text())[0]['id']
    require(candidate not in correction.ids,'Concurrent change overlaps approved correction')
    with connect() as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE')
        db.execute("SET LOCAL lock_timeout='10s'")
        db.execute("SET LOCAL statement_timeout='15s'")
        tables=correction.lock_window(db)
        snapshot=correction.snapshot(db)
        require(normalized(snapshot[0])==correction.original,'Target baseline changed')
        correction.check_readers(db,snapshot[0])
        differences={a['check_name'] for a,b in zip(correction.original_integrity+correction.original_extra,
                     normalized(snapshot[1])+normalized(snapshot[2])) if a!=b}
        require(differences=={'other_learner_profiles','other_chart_revisions'},'Additional unexplained drift')
        recent=db.execute('''SELECT id,enrolment_id,planned_hours,updated_at FROM "Learner".learners
            WHERE NOT(id=ANY(%s)) AND updated_at>'2026-12-31 08:59:43+00' ORDER BY id''',[correction.ids]).fetchall()
        require(len(recent)==1 and recent[0]['id']==candidate and str(recent[0]['planned_hours'])=='354.00'
                and recent[0]['updated_at'].isoformat()=='2026-12-31T09:13:14.446963+00:00',
                'Concurrent profile no longer matches verified transaction')
        require(str(recent[0]['enrolment_id']) in evidence,'Receipt learner identity mismatch')
        # Validate the expected effect of the observed trigger, without writing
        # or searching for unknown historical values.
        chart=db.execute(fingerprint_sql('''SELECT CASE WHEN t.learner_id=%s
            THEN to_jsonb(t)||jsonb_build_object('revision',t.revision-1) ELSE to_jsonb(t) END j
            FROM "Coach".chart_input_revision t WHERE NOT(t.learner_id=ANY(%s))'''),[candidate,correction.ids]).fetchone()
        old=next(r for r in correction.original_extra if r['check_name']=='other_chart_revisions')
        require(chart['fingerprint']==old['fingerprint'] and str(chart['row_count'])==old['row_count'],
                'Chart drift exceeds documented single trigger increment')
        correction.write_evidence('fresh-reconciled',snapshot)
        backups=correction.backups(db)
        backups['profiles']=db.execute('SELECT to_jsonb(l) row FROM "Learner".learners l ORDER BY id').fetchall()
        backups['all_chart']=db.execute('SELECT to_jsonb(r) row FROM "Coach".chart_input_revision r ORDER BY learner_id').fetchall()
        (PACKAGE/'fresh-reconciled-records.private.json').write_text(json.dumps(backups,default=str))
        receipt={'reconciliation':'VERIFIED_CONCURRENT_PLANNED_HOURS_UPDATE',
            'concurrent_changes_preserved':True,'concurrent_profile':recent[0],
            'changed_fields':['planned_hours','updated_at','chart_input_revision.revision'],
            'planned_hours_before':None,'planned_hours_after':'354.00','chart_revision_delta':1,
            'source_session':SOURCE,'source_write_started':'2026-12-31T09:13:11.271Z',
            'prior_updated_at':'Not retained in original fingerprint-only baseline; normal trigger timestamp change',
            'baseline_at':db.execute('SELECT current_timestamp at').fetchone()['at'],
            'locked_source_tables':len(tables),'writes_performed':False,'files':{}}
        names=['fresh-reconciled-learners.csv','fresh-reconciled-integrity.csv',
               'fresh-reconciled-additional-integrity.csv','fresh-reconciled-records.private.json',
               'concurrent-write-receipt.private.json']
        receipt['files']={n:hashlib.sha256((PACKAGE/n).read_bytes()).hexdigest() for n in names}
        db.rollback()
    (PACKAGE/'reconciled-baseline.json').write_text(json.dumps(receipt,default=str,indent=2)+'\n')
    print(json.dumps({'reconciliation':'VERIFIED','fresh_baseline_checks':35,
        'target_learners':45,'concurrent_profile_rows':1,'concurrent_chart_rows':1,
        'preserved_concurrent_changes':True,'database_writes':False}))


if __name__=='__main__':
    main()
