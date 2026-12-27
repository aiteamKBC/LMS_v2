"""Versioned restoration of newer, unreviewed authoritative Production drafts.

The complete Dev draft remains in the reconciliation journal. Accepted
attempts, signatures, existing evidence, canonical identities and planned hours
are never rewritten by this command. Object-byte access is a separate gate.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'docs/audits'))
import rehearse_accepted_assignments as base
from rehearse_merged_assignments import insert_json,all_submission_hashes
from restore_shared_assignment_records import protected
from restore_assignment_week_links import guard_owners,source_assignment
from psycopg.types.json import Jsonb


def validate_draft(a,b):
    if a['uuid']!=b['uuid'] or a['row']['id']!=b['row']['id']:
        raise RuntimeError('Canonical draft identity differs')
    for row in (a['row'],b['row']):
        if row['status']!='draft' or row['activity_type']!='assignment' or any(row.get(k) for k in ('progress_entry_id','reviewed_at','reviewed_by')):
            raise RuntimeError('Only unreviewed, unlinked assignment drafts are eligible')
        if (row.get('full_submission') or {}).get('assignmentAttemptHistory'):
            raise RuntimeError('Attempt history requires separate reconciliation')
    if datetime.fromisoformat(a['row']['submitted_at'])<=datetime.fromisoformat(b['row']['submitted_at']):
        raise RuntimeError('Production draft is not newer')
    for field in ('learner_kind','component_ref','activity_id','assignment_topic_id','planned_otjh'):
        if a['row'].get(field)!=b['row'].get(field):
            raise RuntimeError('Draft business identity or planned hours differ')


def prepare(p,d,ids):
    source,target=base.read_submissions(p,ids,True),base.read_submissions(d,ids)
    if set(source)!=set(ids) or set(target)!=set(ids):
        raise RuntimeError('Draft population changed')
    result=[]
    ecols=base.columns(d,'"Learner".evidence_files')
    for sid in ids:
        a,b=source[sid],target[sid]
        validate_draft(a,b)
        owner=d.execute('''SELECT l.id,l.uuid::text,l.enrolment_id,u.uuid::text account_uuid FROM ONLY "Learner".learners l
            JOIN enrolment."Created_users" u ON u.id=l.enrolment_id WHERE l.uuid::text=%s''',[a['uuid']]).fetchone()
        if not owner or owner['uuid']!=owner['account_uuid'] or b['row']['learner_id']!=owner['id']:
            raise RuntimeError('Canonical account relationship differs')
        plans=base.owned_plan(d,owner['id'],a['row']['component_ref'])
        if len(plans)!=1 or plans[0]['retired_at'] or plans[0]['status']!='active' or len(source_assignment(p,a['uuid'],a['row']['component_ref']))!=1:
            raise RuntimeError('Current assignment ownership is not unique')
        plan=plans[0]
        if b['row']['plan_component_id'] not in (None,plan['plan_component_id']):
            raise RuntimeError('Existing canonical plan relationship conflicts')
        evidence=[]
        for name in a['row'].get('evidence_files') or []:
            files=p.execute('''SELECT to_jsonb(e) record FROM "Learner".evidence_files e
                JOIN ONLY "Learner".learners l ON l.enrolment_id::text=e.learner_id::text AND l.learner_type=e.learner_kind
                WHERE l.uuid::text=%s AND e.original_filename=%s AND (e.component_ref=%s OR e.section_ref=%s)''',
                [a['uuid'],name,a['row']['component_ref'],a['row']['activity_id']]).fetchall()
            if len(files)!=1:
                raise RuntimeError('Evidence filename lacks a unique source identity')
            original=files[0]['record']
            if original['progress_entry_id'] is not None or original['status']!='approved' or original['container']!='evidence-approved':
                raise RuntimeError('Evidence lifecycle or storage mapping needs separate review')
            existing=d.execute('SELECT to_jsonb(e) record FROM "Learner".evidence_files e WHERE id::text=%s OR blob_name=%s',[original['id'],original['blob_name']]).fetchall()
            if existing:
                raise RuntimeError('Expected missing evidence identity/blob already exists')
            record={k:v for k,v in original.items() if k in ecols}
            record.update(learner_profile_id=owner['id'],plan_component_id=plan['plan_component_id'],progress_entry_id=None)
            evidence.append({'source':original,'target':record})
        after=dict(b['row'])
        preserved={'learner_id','legacy_enrolment_id','enrolment_id','plan_component_id','monthly_target_id','quiz_id','progress_entry_id','planned_otjh'}
        after.update({k:v for k,v in a['row'].items() if k in after and k not in preserved})
        after['plan_component_id']=plan['plan_component_id']
        result.append({'source':a,'before':b,'after':after,'owner':owner,'evidence':evidence})
    return result


def preservation(db,owners,ids,evidence_ids):
    state=protected(db,owners,submission_ids=ids,evidence_ids=evidence_ids)
    state['all_other_submissions']=all_submission_hashes(db,ids)
    return state


def main():
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);ap.add_argument('--apply',action='store_true');args=ap.parse_args();folder=args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()):raise RuntimeError('Restricted evidence folder required')
    cases=json.loads((folder/'submission-cases.private.json').read_text())
    ids=sorted(r['id'] for r in cases if r['cause']=='Divergent unreviewed learner work; source audit lacks full content snapshots')
    if len(ids)!=3:raise RuntimeError('Expected three authoritative draft cases')
    p,w=base.connect('production'),base.dev_writer();committed=False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:raise RuntimeError('Another reconciliation is running')
        w.execute("SET LOCAL lock_timeout='60s'")
        w.execute('LOCK TABLE "Learner".learner_training_plan_modules,"Learner".learner_training_plan_weeks,"Learner".learner_training_plan_components IN SHARE MODE')
        w.execute("SET LOCAL lock_timeout='5s'")
        w.execute('LOCK TABLE '+base.SUBMISSIONS+',"Learner".evidence_files IN SHARE ROW EXCLUSIVE MODE')
        rows=prepare(p,w,ids);digest=base.digest(rows)
        if args.apply:
            receipt=json.loads((folder/'draft-content-rehearsal.json').read_text())
            if receipt.get('status')!='PASS' or not receipt.get('rollback_verified') or receipt.get('digest')!=digest:raise RuntimeError('Exact successful rehearsal required')
        evidence_ids=[e['target']['id'] for r in rows for e in r['evidence']]
        if len(evidence_ids)!=6 or len(set(evidence_ids))!=6:raise RuntimeError('Expected six unique missing evidence records')
        owners=guard_owners(w,folder,[r['owner']['id'] for r in rows]);before=preservation(w,owners,ids,evidence_ids)
        base.save(folder,'draft-content-manifest.private.json',rows);base.save(folder,'draft-content-protected-before.private.json',before)
        print(json.dumps({'stage':'verified_baseline','drafts':3,'evidence_metadata':6}),flush=True)
        journal={}
        for row in rows:
            for evidence in row['evidence']:insert_json(w,'"Learner".evidence_files',evidence['target'])
            fields=sorted(k for k in row['after'] if row['after'][k]!=row['before']['row'][k])
            w.execute('WITH x AS (SELECT * FROM jsonb_populate_record(NULL::'+base.SUBMISSIONS+',%s::jsonb)) UPDATE '+base.SUBMISSIONS+' s SET '+','.join('"'+k+'"=x."'+k+'"' for k in fields)+' FROM x WHERE s.id=x.id',[Jsonb(row['after'])])
            journal_id=w.execute('''INSERT INTO "Learner".learner_activity_revisions
                (learner_id,progress_id,report_month,source_system,source_ref,change_kind,before_snapshot,after_snapshot,actor,changed_at)
                VALUES (%s,NULL,NULL,'assignment_parity_restore',%s,'authoritative_unreviewed_draft_restored',%s,%s,%s,clock_timestamp()) RETURNING id''',
                [row['owner']['id'],row['after']['id'],Jsonb(row['before']['row']),Jsonb(row['after']),folder.name]).fetchone()['id']
            journal[journal_id]={'before_snapshot':row['before']['row'],'after_snapshot':row['after']}
        actual=base.read_submissions(w,ids)
        after=preservation(w,owners,ids,evidence_ids);base.save(folder,'draft-content-protected-after.private.json',after)
        if {k:v['row'] for k,v in actual.items()}!={r['after']['id']:r['after'] for r in rows} or after!=before:raise RuntimeError('Draft postimages or protected data differ')
        expected_evidence={e['target']['id']:e['target'] for r in rows for e in r['evidence']}
        if {r['record']['id']:r['record'] for r in w.execute('SELECT to_jsonb(e) record FROM "Learner".evidence_files e WHERE id::text=ANY(%s)',[evidence_ids])}!=expected_evidence:raise RuntimeError('Evidence postimage differs')
        p.rollback();p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if base.read_submissions(p,ids,True)!={r['source']['id']:r['source'] for r in rows}:raise RuntimeError('Late source draft drift')
        for row in rows:
            for evidence in row['evidence']:
                if p.execute('SELECT to_jsonb(e) record FROM "Learner".evidence_files e WHERE id::text=%s',[evidence['source']['id']]).fetchone()['record']!=evidence['source']:raise RuntimeError('Late source evidence drift')
        if args.apply:w.commit();committed=True
        else:w.rollback()
        w.close();w=None;verify=base.connect('development')
        try:
            expected=actual if args.apply else {r['before']['id']:r['before'] for r in rows}
            if base.read_submissions(verify,ids)!=expected or preservation(verify,owners,ids,evidence_ids)!=before:raise RuntimeError('Independent draft readback/preservation failed')
            evidence={r['record']['id']:r['record'] for r in verify.execute('SELECT to_jsonb(e) record FROM "Learner".evidence_files e WHERE id::text=ANY(%s)',[evidence_ids])}
            if evidence!=(expected_evidence if args.apply else {}):raise RuntimeError('Independent evidence readback failed')
            historical={r['id']:{'before_snapshot':r['before_snapshot'],'after_snapshot':r['after_snapshot']} for r in verify.execute('SELECT id,before_snapshot,after_snapshot FROM "Learner".learner_activity_revisions WHERE id=ANY(%s)',[list(journal)])}
            if historical!=(journal if args.apply else {}):raise RuntimeError('Draft history preservation/readback failed')
        finally:verify.close()
        receipt={'status':'PASS','digest':digest,'drafts':3,'evidence_metadata':6,'committed':committed,'rollback_verified':not args.apply,'previous_drafts_preserved_in_journal':True,'object_access':'UNVERIFIED'}
        base.save(folder,'draft-content-commit.json' if args.apply else 'draft-content-rehearsal.json',receipt);print(json.dumps(receipt),flush=True)
    except Exception as exc:
        base.save(folder,'draft-content-error.private.json',{'error':type(exc).__name__,'detail':str(exc),'committed':committed});raise
    finally:
        if w is not None:w.rollback();w.close()
        p.close()


if __name__=='__main__':
    try:main()
    except Exception as exc:print(json.dumps({'status':'BLOCKED','error':type(exc).__name__}));raise SystemExit(1)
