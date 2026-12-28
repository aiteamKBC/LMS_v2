"""Targeted read-only follow-up. All learner data stays in restricted artifacts."""
import json
from pathlib import Path
import os
from datetime import datetime, timezone
from psycopg import sql
from final_reconciliation_guard import connect, read, save, require
from restore_production_plan_coverage import secure_folder

ROOT = Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups'
BASE = ROOT / 'final-readonly-reconciliation-20261227T095803Z'
FINAL = ROOT / 'final-learning-postcommit-20261227T111841973470Z'


def rows(db, schema, table, clause='', parameters=None):
    return [r['r'] for r in db.execute(sql.SQL('SELECT to_jsonb(t) r FROM {} t ').format(sql.Identifier(schema, table)) + sql.SQL(clause), parameters)]


def main():
    folder = secure_folder('remaining-reconciliation-investigation')
    cases = {r['case']:r for r in read(BASE/'actionable-cases.private.json')}
    held = [cases[r['case']] for r in read(FINAL/'remaining.private.json')['held']]
    ksbs = read(FINAL/'six-unresolved-ksb-cases.private.json')
    hours = [r for r in read(BASE/'hours-actions.private.json') if r['status']=='BLOCKED']
    quality = read(BASE/'source-only-quality-results.private.json')
    quiz = [r for r in read(FINAL/'remaining.private.json')['field_differences'] if r['fields']==['component_ref']]
    new = read(FINAL/'production-concurrent-new-progress.private.json')['rows']
    ids = sorted({r['submission_id'] for r in held}|{r['submission'] for r in ksbs+hours}|{r['id'] for r in quality}|{r['submission_id'] for r in quiz})
    uuids = sorted({r['learner_uuid'] for r in held+ksbs+hours}|{r['uuid'] for r in quality+new})
    save(folder,'scope.private.json',dict(held=held,ksbs=ksbs,hours=hours,quality=quality,quiz=quiz,new=new))
    source_components = set()
    source_quizzes = {5979}
    source_quizzes.update(int(r['r']['quiz_ref']) for r in new if str(r['r'].get('quiz_ref') or '').isdigit())
    for env in ('production','development'):
        db=connect(env)
        try:
            identity=db.execute("SELECT current_database() database,current_setting('neon.branch_id',true) branch,current_setting('transaction_read_only') read_only").fetchone()
            require(identity['read_only']=='on','Read-only transaction required')
            data={'identity':identity,'captured_at':datetime.now(timezone.utc).isoformat()}
            data['submissions']=rows(db,'Learner','learning_reflection_submissions','WHERE id::text=ANY(%s)',[ids])
            other_owners=[r['learner_id'] for r in data['submissions']]
            owner_field='enrolment_id' if env=='production' else 'id'
            data['owners']=rows(db,'Learner','learners',f'WHERE uuid::text=ANY(%s) OR {owner_field}::text=ANY(%s)',[uuids,[str(i) for i in other_owners]])
            owners=[r['id'] for r in data['owners']]
            progress_ids={r[env+'_progress'] for r in ksbs}
            progress_ids.update(r[env+'_progress']['id'] for r in hours)
            progress_ids.update(r['r']['id'] for r in new)
            progress_ids.update(r['progress_entry_id'] for r in data['submissions'] if r.get('progress_entry_id'))
            # Full progress for only affected owners permits identity/attempt searches without title matching.
            data['progress']=rows(db,'Learner','learner_progress_entries','WHERE learner_id=ANY(%s) OR id=ANY(%s)',[owners,sorted(progress_ids)])
            components={r.get('component_ref') for r in data['submissions']}|{r['r'].get('component_ref') for r in new}
            components.update(r.get('component_ref') for r in data['progress'] if r['id'] in progress_ids)
            components.discard(None);components.discard('')
            if env == 'production':
                source_components.update(components)
            components.update(source_components)
            data['components']=rows(db,'curriculum','components','WHERE id=ANY(%s)',[sorted(components)])
            data['plan_components']= [x['r'] for x in db.execute('''SELECT to_jsonb(c)||jsonb_build_object('owner_id',m.learner_id,'owner_module',to_jsonb(m),'owner_week',to_jsonb(w)) r
              FROM "Learner".learner_training_plan_components c JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id
              JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id
              WHERE m.learner_id=ANY(%s) AND c.curriculum_component_id=ANY(%s)''',[owners,sorted(components)])]
            data['hours_audit']=rows(db,'curriculum','module_hours_audit','WHERE entity_id::text=ANY(%s)',[sorted(components)])
            table='learner_progress_ksbs' if env=='production' else 'ksb_learner_progress'
            data['ksb']=rows(db,'Learner',table,'WHERE progress_id=ANY(%s)',[sorted(progress_ids)])
            if env=='development':
                data['component_mappings']=[x['r'] for x in db.execute('''SELECT to_jsonb(m)||jsonb_build_object('definition',to_jsonb(d)) r
                    FROM curriculum.ksb_component_mappings m LEFT JOIN curriculum.ksb_standard_definitions d ON d.id=m.standard_ksb_id WHERE component_id=ANY(%s)''',[sorted(components)])]
                definition_ids=[r['standard_ksb_id'] for r in data['ksb'] if r.get('standard_ksb_id')]
                data['definitions']=rows(db,'curriculum','ksb_standard_definitions','WHERE id=ANY(%s)',[definition_ids])
                data['extras']=rows(db,'Learner','extra_activities','WHERE source_reflection_id::text=ANY(%s)',[ids])
            else:
                data['component_mappings']=rows(db,'curriculum','ksb_mappings','WHERE component_id=ANY(%s)',[sorted(components)])
            quiz_ids=set(source_quizzes)
            for x in data['progress']:
                if x['id'] in progress_ids and x.get('quiz_ref') and str(x['quiz_ref']).isdigit():quiz_ids.add(int(x['quiz_ref']))
            for x in data['submissions']:
                if x.get('quiz_id'):quiz_ids.add(int(x['quiz_id']))
            if env == 'production':
                source_quizzes.update(quiz_ids)
            data['quizzes']=rows(db,'curriculum','quizzes','WHERE id=ANY(%s)',[sorted(quiz_ids)])
            data['quiz_links']=rows(db,'curriculum','quiz_component_links','WHERE quiz_id=ANY(%s)',[sorted(quiz_ids)])
            data['targets']=rows(db,'Learner','learner_monthly_targets','WHERE learner_id=ANY(%s)',[owners])
            data['signatures']=rows(db,'Learner','learner_monthly_signatures','WHERE learner_id=ANY(%s)',[owners])
            aptems=[str(r['aptem_id']) for r in data['owners'] if r.get('aptem_id')]
            data['signoffs']=rows(db,'Learner','monthly_audit_signoffs','WHERE learner_id::text=ANY(%s)',[aptems])
            data['transfer_requests']=rows(db,'Learner','progress_transfer_requests','WHERE learner_id=ANY(%s)',[owners])
            data['settings_history']=rows(db,'Learner','learner_activity_settings_history','WHERE aptem_id::text=ANY(%s)',[aptems])
            data['schema']={t:[r['column_name'] for r in db.execute('SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s',['Learner',t])] for t in ['learning_reflection_submissions','learner_progress_entries']}
            save(folder,env+'-targeted.private.json',data)
            print(json.dumps({'environment':env,'read_only':True,'owners':len(owners),'submissions':len(data['submissions']),'progress':len(data['progress']),'target_ksbs':len(data['ksb'])}),flush=True)
        finally:db.close()
    print(json.dumps({'folder':str(folder),'database_writes':False}),flush=True)


if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','error':type(error).__name__,'sqlstate':getattr(error,'sqlstate',None)}),flush=True)
        raise SystemExit(1)
