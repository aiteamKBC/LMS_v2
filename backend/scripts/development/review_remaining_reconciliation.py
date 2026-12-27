"""Read-only evidence capture for held decisions and repeated activity keys."""
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter
from psycopg import sql
from final_reconciliation_guard import connect, read, save, require
from restore_production_plan_coverage import secure_folder

PRIVATE = Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups'
REPAIR = PRIVATE / 'remaining-learning-recovery-20261227T115445810179Z'
PREVIOUS = PRIVATE / 'final-learning-postcommit-20261227T121156880541Z'
INVESTIGATION = PRIVATE / 'remaining-reconciliation-investigation-20261227T113843329304Z'


def rows(db, schema, table, where='', params=None):
    return [r['r'] for r in db.execute(sql.SQL('SELECT to_jsonb(t) r FROM {} t ').format(sql.Identifier(schema, table)) + sql.SQL(where), params)]


def capture(folder=None):
    folder = folder or secure_folder('remaining-decision-review')
    cases = [r for r in read(REPAIR/'FINAL-CASE-REPORT.private.json') if r['status']=='BLOCKED_UNCHANGED']
    new = read(REPAIR/'further-production-activity.private.json')
    groups = read(PREVIOUS/'duplicate-candidates.private.json')['canonical']
    ids = sorted({i for g in groups for i in g['progress_ids']})
    submissions = sorted({r['record_identity']['submission_id'] for r in cases if r['record_identity'].get('submission_id')})
    ext = read(PREVIOUS/'external-learner-relationship-changes.private.json')
    uuids = sorted({r['learner_uuid'] for r in cases} | {r['production_owner']['uuid'] for r in new} | {r['after']['uuid'] for r in ext})
    save(folder,'scope.private.json',dict(cases=cases,new=new,groups=groups,external=ext))
    d=connect('development');p=connect('production')
    try:
        owners={}
        for env,db in [('development',d),('production',p)]:
            identity=db.execute("SELECT current_database() database,current_setting('neon.branch_id',true) branch,current_setting('transaction_read_only') read_only").fetchone()
            require(identity['read_only']=='on','Read-only required')
            standard='standard_ref,standard_version' if env=='development' else 'NULL::text standard_ref,NULL::text standard_version'
            owners[env]=db.execute('SELECT id,uuid::text,enrolment_id,learner_type,full_name,aptem_id,programme_id,cohort_id,group_id,'+standard+' FROM ONLY "Learner".learners').fetchall()
            save(folder,env+'-identity.json',identity)
            save(folder,env+'-owners.private.json',owners[env])
        du={r['id']:r for r in owners['development']};pu={r['uuid']:r for r in owners['production']}
        affected=sorted(set(uuids)|{du[g['learner_id']]['uuid'] for g in groups})
        source_owners=[pu[u]['id'] for u in affected]
        dev_owners=[r['id'] for r in owners['development'] if r['uuid'] in affected]
        # Full affected-owner context avoids classifying a retry or alias in isolation.
        snapshots={}
        for env,db,owner_ids in [('development',d,dev_owners),('production',p,source_owners)]:
            checkpoint=folder/(env+'-progress-checkpoint.private.json')
            if checkpoint.exists():
                snap=read(checkpoint)
                pids=[r['id'] for r in snap['full_progress']]
            else:
                snap={'captured_at':datetime.now(timezone.utc).isoformat()}
                fields='id,learner_id,kind,passed,accepted,quiz_ref,component_ref,component_type,source_system,source_activity_id,source_attempt_key,canonical_activity_key,actual_seconds,actual_basis,expected_otjh,claimed_seconds,verified_seconds,reported_time,time_tracking_source,time_tracking_session_ref,component_link_source,submitted_at,declared_completed_at,started_at,reporting_month,reporting_started_at,reporting_ended_at,deleted_at,ssot_created_at,ssot_updated_at,attempt,grade,achieved_score,total_score'
                snap['progress']=[]
                for offset in range(0,len(owner_ids),5):
                    snap['progress'].extend(db.execute('SELECT '+fields+''',jsonb_build_object('original_source_ref',source_payload->'original_source_ref','retakeTimeChoice',source_payload->'retakeTimeChoice','retakePreviousSeconds',source_payload->'retakePreviousSeconds','production_native_restore',source_payload->'production_native_restore') source_payload
                        FROM "Learner".learner_progress_entries WHERE learner_id=ANY(%s)''',[owner_ids[offset:offset+5]]).fetchall())
                target_ids=set(ids) if env=='development' else {r['source']['id'] for r in new}
                target_ids.update(r['record_identity'].get(env+'_progress_id') for r in cases)
                if env=='production':
                    target_ids.update(r['id'] for r in snap['progress'] if r.get('canonical_activity_key') in {g['canonical_activity_key'] for g in groups})
                target_ids.discard(None)
                snap['full_progress']=[]
                for offset in range(0,len(target_ids),50):
                    snap['full_progress'].extend(rows(db,'Learner','learner_progress_entries','WHERE id=ANY(%s)',[sorted(target_ids)[offset:offset+50]]))
                pids=[r['id'] for r in snap['full_progress']]
                save(folder,env+'-progress-checkpoint.private.json',snap)
            print(json.dumps({'stage':env+'_progress','context':len(snap['progress']),'full':len(pids)}),flush=True)
            snap['ksb']=rows(db,'Learner','ksb_learner_progress' if env=='development' else 'learner_progress_ksbs','WHERE progress_id=ANY(%s)',[pids])
            snap['submissions']=rows(db,'Learner','learning_reflection_submissions','WHERE id::text=ANY(%s)',[submissions])
            snap['signatures']=[r['r'] for r in db.execute('''SELECT jsonb_build_object('id',id,'learner_id',learner_id,'report_month',report_month,'signed_at',to_jsonb(t)->'signed_at','role',to_jsonb(t)->'role','row_hash',md5(to_jsonb(t)::text)) r FROM "Learner".learner_monthly_signatures t WHERE learner_id=ANY(%s)''',[owner_ids])]
            status_column='month_status' if env=='development' else 'NULL::text month_status'
            snap['targets']=db.execute('SELECT id,learner_id,report_month,'+status_column+' FROM "Learner".learner_monthly_targets WHERE learner_id=ANY(%s)',[owner_ids]).fetchall()
            snap['transfers']=rows(db,'Learner','progress_transfer_requests','WHERE learner_id=ANY(%s)',[owner_ids])
            aptems=[str(r['aptem_id']) for r in owners[env] if r['id'] in owner_ids and r.get('aptem_id')]
            for schema in ['Learner','Audit']:
                snap[schema+'_signoffs']=rows(db,schema,'monthly_audit_signoffs','WHERE learner_id::text=ANY(%s)',[aptems])
            if env=='development':
                for key,table,field in [('segments','learner_activity_reporting_segments','progress_id'),('sources','learner_activity_sources','canonical_progress_id')]:
                    snap[key]=rows(db,'Learner',table,'WHERE '+field+'=ANY(%s)',[pids])
                snap['history_links']=rows(db,'Learner','learner_progress_historical_components','WHERE progress_id=ANY(%s)',[pids])
                snap['extras']=rows(db,'Learner','extra_activities','WHERE learner_id=ANY(%s)',[owner_ids])
            snapshots[env]=snap
            save(folder,env+'-snapshot.private.json',snap)
            print(json.dumps({'stage':env,'owners':len(owner_ids),'progress':len(pids),'ksb':len(snap['ksb']),'read_only':True}),flush=True)
        current=d.execute('''SELECT p.learner_id,p.canonical_activity_key,array_agg(p.id ORDER BY p.id) progress_ids
            FROM "Learner".learner_progress_entries p JOIN ONLY "Learner".learners l ON l.id=p.learner_id
            WHERE l.uuid::text=ANY(%s) AND p.accepted AND p.deleted_at IS NULL AND coalesce(p.canonical_activity_key,'')<>''
            GROUP BY p.learner_id,p.canonical_activity_key HAVING count(*)>1 ORDER BY 1,2''',
            [sorted(set(pu)&{r['uuid'] for r in owners['development']})]).fetchall()
        same=lambda values:sorted(json.dumps(r,sort_keys=True) for r in values)
        save(folder,'group-continuity.json',{'baseline':len(groups),'current':len(current),'unchanged':same(groups)==same(current)})
        save(folder,'current-groups.private.json',current)
        # Target curriculum/plan relationships for all held cases and new records.
        components={r['source'].get('component_ref') for r in new}
        for snap in snapshots.values():components.update(r.get('component_ref') for r in snap['submissions'])
        components.discard(None);components.discard('')
        for env,db,owner_ids in [('development',d,dev_owners),('production',p,source_owners)]:
            authority={}
            authority['components']=rows(db,'curriculum','components','WHERE id=ANY(%s)',[sorted(components)])
            authority['hours_audit']=rows(db,'curriculum','module_hours_audit','WHERE entity_id::text=ANY(%s)',[sorted(components)])
            authority['plans']=[r['r'] for r in db.execute('''SELECT to_jsonb(c)||jsonb_build_object('owner_id',m.learner_id,'owner_module',to_jsonb(m),'owner_week',to_jsonb(w)) r
              FROM "Learner".learner_training_plan_components c JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id
              JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id WHERE m.learner_id=ANY(%s) AND c.curriculum_component_id=ANY(%s)''',[owner_ids,sorted(components)])]
            authority['quiz']=rows(db,'curriculum','quizzes','WHERE id=2661')
            authority['quiz_links']=rows(db,'curriculum','quiz_component_links','WHERE quiz_id=2661')
            authority['component_mappings']=rows(db,'curriculum','ksb_component_mappings' if env=='development' else 'ksb_mappings','WHERE component_id=ANY(%s)',[sorted(components)])
            if env=='development':
                authority['definitions']=rows(db,'curriculum','ksb_standard_definitions')
                authority['versions']=rows(db,'curriculum','ksb_standard_versions')
                authority['programmes']=rows(db,'curriculum','programmes')
            save(folder,env+'-authority.private.json',authority)
        print(json.dumps({'folder':str(folder),'baseline_groups':len(groups),'baseline_rows':len(ids),'database_writes':False}),flush=True)
    finally:p.close();d.close()


if __name__=='__main__':
    import sys
    capture(Path(sys.argv[1]) if len(sys.argv)>1 else None)
