"""Restore a proven later draft while retaining its older accepted ledger."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'docs/audits'))
import rehearse_accepted_assignments as base
from restore_assignment_week_links import guard_owners, source_assignment
from restore_shared_assignment_records import protected
from assignment_attempt_lineage import verify_ledgers
from psycopg.types.json import Jsonb


def main():
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);ap.add_argument('--apply',action='store_true');args=ap.parse_args();folder=args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()):raise RuntimeError('Restricted evidence path required')
    candidates=list(json.loads((folder/'verified-attempt-lineage.private.json').read_text()))
    p,w=base.connect('production'),base.dev_writer();committed=False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:raise RuntimeError('Another reconciliation is running')
        w.execute("SET LOCAL lock_timeout='60s'")
        w.execute('LOCK TABLE "Learner".learner_training_plan_modules,"Learner".learner_training_plan_weeks,"Learner".learner_training_plan_components IN SHARE MODE')
        w.execute("SET LOCAL lock_timeout='5s'")
        w.execute('LOCK TABLE '+base.SUBMISSIONS+' IN SHARE ROW EXCLUSIVE MODE')
        source=base.read_submissions(p,candidates,True);target=base.read_submissions(w,candidates)
        selected=[sid for sid in candidates if source[sid]['row']['status']=='draft']
        if len(selected)!=1:raise RuntimeError('Exactly one later draft expected')
        sid=selected[0];a,b=source[sid],target[sid]
        proof=verify_ledgers(p,w,a,b)
        if a['row'].get('evidence_files'):raise RuntimeError('Later draft attachments require separate mapping')
        owner=w.execute('''SELECT l.id,l.uuid::text,u.uuid::text account_uuid FROM ONLY "Learner".learners l
            JOIN enrolment."Created_users" u ON u.id=l.enrolment_id WHERE l.id=%s''',[b['row']['learner_id']]).fetchone()
        if not owner or owner['uuid']!=a['uuid'] or owner['account_uuid']!=a['uuid']:raise RuntimeError('Canonical owner relationship differs')
        plans=base.owned_plan(w,owner['id'],a['row']['component_ref'])
        if len(plans)!=1 or plans[0]['plan_component_id']!=b['row']['plan_component_id'] or plans[0]['retired_at'] or len(source_assignment(p,a['uuid'],a['row']['component_ref']))!=1:raise RuntimeError('Current assignment relationship differs')
        preserved={'learner_id','legacy_enrolment_id','enrolment_id','plan_component_id','monthly_target_id','quiz_id','planned_otjh'}
        after={**b['row'],**{k:v for k,v in a['row'].items() if k in b['row'] and k not in preserved}}
        manifest=dict(source=a,before=b,after=after,proof=proof)
        digest=base.digest(manifest)
        if args.apply:
            receipt=json.loads((folder/'later-draft-rehearsal.json').read_text())
            if receipt.get('status')!='PASS' or not receipt.get('rollback_verified') or receipt.get('digest')!=digest:raise RuntimeError('Exact successful rehearsal required')
        owners=guard_owners(w,folder,[owner['id']]);before=protected(w,owners,submission_ids=[sid])
        base.save(folder,'later-draft-manifest.private.json',manifest)
        base.save(folder,'later-draft-protected-before.private.json',before)
        fields=[k for k,v in after.items() if v!=b['row'][k]]
        w.execute('WITH x AS (SELECT * FROM jsonb_populate_record(NULL::'+base.SUBMISSIONS+',%s::jsonb)) UPDATE '+base.SUBMISSIONS+' s SET '+','.join('"'+k+'"=x."'+k+'"' for k in fields)+' FROM x WHERE s.id=x.id',[Jsonb(after)])
        journal=w.execute('''INSERT INTO "Learner".learner_activity_revisions
            (learner_id,progress_id,report_month,source_system,source_ref,change_kind,before_snapshot,after_snapshot,actor,changed_at)
            VALUES (%s,%s,NULL,'assignment_parity_restore',%s,'later_draft_previous_attempt_preserved',%s,%s,%s,clock_timestamp()) RETURNING id''',
            [owner['id'],b['row']['progress_entry_id'],sid,Jsonb(b['row']),Jsonb(after),folder.name]).fetchone()['id']
        actual=base.read_submissions(w,[sid])
        guarded=protected(w,owners,submission_ids=[sid]);base.save(folder,'later-draft-protected-after.private.json',guarded)
        if actual[sid]['row']!=after or guarded!=before:raise RuntimeError('Current draft or historical preservation differs')
        p.rollback();p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if base.read_submissions(p,[sid],True)[sid]!=a or verify_ledgers(p,w,a,b)!=proof:raise RuntimeError('Late source attempt lineage drift')
        if args.apply:w.commit();committed=True
        else:w.rollback()
        w.close();w=None;verify=base.connect('development')
        try:
            if base.read_submissions(verify,[sid])!={sid:actual[sid] if args.apply else b} or protected(verify,owners,submission_ids=[sid])!=before:raise RuntimeError('Independent draft/history verification failed')
            revision=verify.execute('SELECT before_snapshot,after_snapshot,progress_id FROM "Learner".learner_activity_revisions WHERE id=%s',[journal]).fetchone()
            expected=dict(before_snapshot=b['row'],after_snapshot=after,progress_id=b['row']['progress_entry_id']) if args.apply else None
            if revision!=expected:raise RuntimeError('Independent prior-attempt journal verification failed')
        finally:verify.close()
        receipt=dict(status='PASS',digest=digest,committed=committed,rollback_verified=not args.apply,submissions=1,old_accepted_progress_preserved=True,previous_submission_preserved_in_journal=True)
        base.save(folder,'later-draft-commit.json' if args.apply else 'later-draft-rehearsal.json',receipt);print(json.dumps(receipt),flush=True)
    except Exception as exc:
        base.save(folder,'later-draft-error.private.json',dict(error=type(exc).__name__,detail=str(exc),committed=committed));raise
    finally:
        if w is not None:w.rollback();w.close()
        p.close()


if __name__=='__main__':
    try:main()
    except Exception as exc:print(json.dumps({'status':'BLOCKED','error':type(exc).__name__}));raise SystemExit(1)
