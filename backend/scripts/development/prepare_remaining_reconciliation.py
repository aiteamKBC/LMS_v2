"""Prepare the explicitly authorized follow-up; no database writes here."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import argparse
import json
from psycopg.rows import tuple_row
from final_reconciliation_guard import read, save, require, digest, selected, validate, verify_dev_guards
from prepare_final_reconciliation import Builder, row, columns, ROOT
from learner_api.ksb_definition_links import assigned_definition_ids
from sync_shared_native_progress import quiz_graph, quiz_definitions, question_definitions, QUIZ_TABLES


def main():
    ap=argparse.ArgumentParser();ap.add_argument('investigation',type=Path);args=ap.parse_args();f=args.investigation
    base=f.parent/'final-readonly-reconciliation-20261227T095803Z';b=Builder(base,'remaining-learning-recovery')
    cases={r['case']:r for r in read(f/'CASE-REPORT.private.json')}
    sources={r['id']:r for r in read(f/'production-targeted.private.json')['submissions']}
    scopes=[];native=[];source_graph=None;next_scope=0
    def protect(case,owner,source):
        nonlocal next_scope
        months={str(source[k])[:7] for k in ('submitted_at','date_completed','declared_completed_at','reporting_started_at','reporting_ended_at','reporting_month') if source.get(k)}
        if not months and source.get('ssot_created_at'):months.add(str(source['ssot_created_at'])[:7])
        if source.get('monthly_target_id'):
            target=row(b.d,'Learner','learner_monthly_targets',['id'],[source['monthly_target_id']]);require(target['learner_id']==owner,'Monthly owner differs');months.add(target['report_month']);b.guard('dev_guards','Learner','learner_monthly_targets',['id'],target)
        require(months,'Reporting scope unavailable')
        for month in sorted(months):
            require(len(month)==7,'Invalid reporting month');next_scope+=1;scopes.append({'key':next_scope,'case':case,'learner_id':owner,'report_month':month})
    def guard_plan(plan_id,owner):
        c=row(b.d,'Learner','learner_training_plan_components',['id'],[plan_id]);w=row(b.d,'Learner','learner_training_plan_weeks',['id'],[c['plan_week_id']]);m=row(b.d,'Learner','learner_training_plan_modules',['id'],[w['plan_module_id']])
        require(m['learner_id']==owner and not c.get('retired_at') and not m.get('retired_at'),'Plan ownership or retirement changed')
        for table,value in [('learner_training_plan_components',c),('learner_training_plan_weeks',w),('learner_training_plan_modules',m)]:b.guard('dev_guards','Learner',table,['id'],value)
        comp=row(b.d,'curriculum','components',['id'],[c['curriculum_component_id']]);require(comp['status']=='active','Owned component no longer active');b.guard('dev_guards','curriculum','components',['id'],comp)
        return c
    def ksb(source,owner,progress,case):
        with b.d.cursor(row_factory=tuple_row) as cur:assigned=assigned_definition_ids(cur,[owner],[source])
        definition=assigned.get((owner,source['ksb_code'].strip().upper()));require(definition is not None,'Assigned KSB definition ambiguous')
        b.guard('dev_guards','curriculum','ksb_standard_definitions',['id'],row(b.d,'curriculum','ksb_standard_definitions',['id'],[definition]))
        target={k:source[k] for k in ('position','ksb_code','weight')}
        target.update({k:source.get(k) or '' for k in ('ksb_description','source_type','source_id','classification','weight_class')})
        target.update(progress_id=progress,standard_ksb_id=definition,legacy_definition_snapshot=source,is_excluded=False)
        b.operations.append({'table':'ksb','mode':'insert','data':target,'owner':owner,'case':case})
        b.guard('source_guards','Learner','learner_progress_ksbs',['progress_id','position'],source)
    try:
        session={r['case']:r for r in read(f/'session-authority.private.json')['development']}
        supplementary=read(f/'development-lineage-supplement.private.json')
        for case in ('C001','C022','C054'):
            c=cases[case];sid=c['record_identity']['submission_id'];s,po,owner=b.source_submission(sid,c['learner_uuid']);require(s==sources[sid],'Investigated source submission changed')
            require(s['status'] in ('draft','submitted_for_tutor_review') and s.get('progress_entry_id') is None and not s.get('monthly_target_id'),'Unexpected credit or reporting pointer')
            plan=None
            if case in session:
                proof=session[case];component=row(b.d,'curriculum','components',['id'],[s['component_ref']]);require(component==proof['component'] and component['type']=='live_session' and component['status']=='active','Session component changed')
                module=row(b.d,'Learner','learner_training_plan_modules',['id'],[proof['owner_module'][0]['id']]);require(module==proof['owner_module'][0] and module['learner_id']==owner['id'] and not module.get('retired_at'),'Session assignment changed')
                require(module['curriculum_module_id']==component['module_catalogue_id'],'Session module identity differs')
                occurrence=row(b.d,'curriculum','live_session_occurrences',['id'],[component['settings_json']['teamsOccurrenceId']]);require(occurrence['live_session_id']==component['settings_json']['teamsLiveSessionId'],'Session occurrence rebound')
                b.guard('dev_guards','curriculum','components',['id'],component);b.guard('dev_guards','Learner','learner_training_plan_modules',['id'],module);b.guard('dev_guards','curriculum','live_session_occurrences',['id'],occurrence)
                require(not b.d.execute('''SELECT 1 FROM "Learner".learner_training_plan_components c JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id WHERE m.learner_id=%s AND c.curriculum_component_id=%s''',[owner['id'],s['component_ref']]).fetchone(),'Session plan pointer appeared; re-evaluate lineage')
            else:
                links=[r['r'] for r in b.d.execute('SELECT to_jsonb(t) r FROM curriculum.quiz_component_links t WHERE quiz_id=5979 ORDER BY id')]
                expected=sorted([x for x in supplementary['quiz_links'] if x['quiz_id']==5979],key=lambda x:x['id']);require(links==expected,'Quiz linkage changed')
                plans=b.d.execute('''SELECT c.id FROM "Learner".learner_training_plan_components c JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id WHERE m.learner_id=%s AND c.curriculum_component_id=ANY(%s) AND c.retired_at IS NULL''',[owner['id'],[x['component_id'] for x in links]]).fetchall();require(len(plans)==1,'Quiz owned plan ambiguous');plan=guard_plan(plans[0]['id'],owner['id'])['id']
                for link in links:b.guard('dev_guards','curriculum','quiz_component_links',['id'],link)
                b.guard('dev_guards','curriculum','quizzes',['id'],row(b.d,'curriculum','quizzes',['id'],[5979]))
            protect(case,owner['id'],s)
            target={k:v for k,v in s.items() if k in columns(b.d,'learning_reflection_submissions')};target.update(learner_id=owner['id'],legacy_enrolment_id=str(owner['enrolment_id']),plan_component_id=plan,progress_entry_id=None)
            require(selected(b.d,'submissions',target) is None,'Submission already restored')
            b.operations.append({'table':'submissions','mode':'insert','data':target,'case':case});b.absences.append({'kind':'submission','owner':owner['id'],'activity':s['activity_id'],'source':sid})
        authority={r['case']:r for r in read(f/'ksb-authority.private.json')}
        for case in ('K014','K026'):
            c=cases[case];_,owner=b.owner(c['learner_uuid']);proof=authority[case];pr=row(b.d,'Learner','learner_progress_entries',['id'],[c['record_identity']['development_progress_id']]);source=row(b.p,'Learner','learner_progress_entries',['id'],[c['record_identity']['production_progress_id']])
            require(pr['learner_id']==owner['id'] and pr['source_payload']['production_native_restore']['source_progress_id']==source['id'],'Historical native lineage differs')
            require(pr['accepted'] and not pr['deleted_at'],'Historical parent not active accepted')
            b.guard('dev_guards','Learner','learner_progress_entries',['id'],pr);b.guard('source_guards','Learner','learner_progress_entries',['id'],source);protect(case,owner['id'],pr)
            require(not b.d.execute('SELECT 1 FROM "Learner".ksb_learner_progress WHERE progress_id=%s',[pr['id']]).fetchone(),'Historical children already represented')
            for previous in proof['source_mappings']:
                source_child=row(b.p,'Learner','learner_progress_ksbs',['progress_id','position'],[source['id'],previous['position']]);require(source_child==previous,'Historical child drift');ksb(source_child,owner['id'],pr['id'],case)
            for mapping in proof['component_mappings']:
                value=row(b.d,'curriculum','ksb_component_mappings',['id'],[mapping['id']]);require(value=={k:v for k,v in mapping.items() if k!='definition'},'Component KSB mapping changed');b.guard('dev_guards','curriculum','ksb_component_mappings',['id'],value)
        auth={r['case']:r for r in read(f/'new-progress-authority.private.json')};graph_progress=[];symbols={}
        for item in read(f/'new-progress-lineage.private.json'):
            case=item['case'];source=row(b.p,'Learner','learner_progress_entries',['id'],[item['source']['id']]);require(source==item['source'],'New source progress drift');po,owner=b.owner(item['learner_uuid']);require(source['learner_id']==po['id'],'Native source owner mismatch')
            require(source['accepted'] and not source['deleted_at'] and source['actual_seconds'] is None and not source['source_system'] and not source['source_activity_id'],'Native source eligibility differs')
            require(source.get('plan_component_id') is None and source.get('monthly_target_id') is None,'Source canonical parent requires remapping review')
            plan=guard_plan(auth[case]['owned_plans'][0]['id'],owner['id']);require(plan['curriculum_component_id']==auth[case]['owned_plans'][0]['curriculum_component_id'],'Native plan changed')
            if source['kind'] in ('quiz','quiz_reading'):
                require(quiz_definitions(b.p,[source['quiz_ref']])==quiz_definitions(b.d,[source['quiz_ref']],True),'Quiz definitions differ')
                q=row(b.d,'curriculum','quizzes',['id'],[int(source['quiz_ref'])]);b.guard('dev_guards','curriculum','quizzes',['id'],q);b.guard('source_guards','curriculum','quizzes',['id'],row(b.p,'curriculum','quizzes',['id'],[int(source['quiz_ref'])]))
                links=[x for x in auth[case]['quiz_links'] if x['component_id']==plan['curriculum_component_id']];require(len(links)==1,'Native quiz linkage ambiguous');b.guard('dev_guards','curriculum','quiz_component_links',['id'],row(b.d,'curriculum','quiz_component_links',['id'],[links[0]['id']]))
            else:
                require(plan['curriculum_component_id']==source['component_ref'],'Native component differs')
                if source['component_type']=='live_session':
                    component=row(b.d,'curriculum','components',['id'],[source['component_ref']]);oid=component['settings_json']['teamsOccurrenceId']
                    for side,db,learner in [('source_guards',b.p,po['id']),('dev_guards',b.d,owner['id'])]:
                        attendance=[x['r'] for x in db.execute('SELECT to_jsonb(a) r FROM curriculum.live_session_learner_attendance a WHERE learner_profile_id=%s AND occurrence_id=%s',[learner,oid])]
                        require(len(attendance)==1 and attendance[0]['attendance_status']=='absent' and attendance[0]['attended_seconds']==0,'Existing session attendance requires separate credit reconciliation')
                        b.guard(side,'curriculum','live_session_learner_attendance',['id'],attendance[0])
                    b.guard('dev_guards','curriculum','live_session_occurrences',['id'],row(b.d,'curriculum','live_session_occurrences',['id'],[oid]))
                    b.absences.append({'kind':'attendance_credit','owner':owner['id'],'component':component['id'],'occurrence':oid})
            protect(case,owner['id'],source);symbol='$progress:'+str(source['id']);symbols[source['id']]=symbol
            target={k:v for k,v in source.items() if k in columns(b.d,'learner_progress_entries') and k not in ('id','learner_id','entry_order','ssot_created_at','ssot_updated_at')}
            target.update(learner_id=owner['id'],entry_order='$next_entry_order',plan_component_id=plan['id'])
            target['source_payload']={**(source.get('source_payload') or {}),'production_native_restore':{'actor':b.folder.name,'source_progress_id':source['id'],'source_entry_order':source['entry_order'],'source_fingerprint':digest(source)}}
            b.operations.append({'table':'progress','mode':'insert','symbol':symbol,'data':target,'case':case});b.guard('source_guards','Learner','learner_progress_entries',['id'],source);native.append({'uuid':item['learner_uuid'],'owner':owner['id'],'record':source})
            for previous in item['ksbs']:
                child=row(b.p,'Learner','learner_progress_ksbs',['progress_id','position'],[source['id'],previous['position']]);require(child==previous,'New source child changed');ksb(child,owner['id'],symbol,case)
            if source['kind']=='quiz':graph_progress.append(source['id'])
        graph=quiz_graph(b.p,graph_progress);require(question_definitions(b.p,graph)==question_definitions(b.d,graph),'Quiz question definitions differ')
        require([len(graph[k]) for k in QUIZ_TABLES]==[20,0,20,0],'Unexpected quiz answer population')
        tagmap={QUIZ_TABLES[0]:'quiz_answers',QUIZ_TABLES[1]:'quiz_chosen',QUIZ_TABLES[2]:'quiz_correct',QUIZ_TABLES[3]:'quiz_grades'}
        for table in QUIZ_TABLES:
            for original in graph[table]:
                data={k:v for k,v in original.items() if k!='id'};keys=['id'] if 'id' in original else ['quiz_answer_id','position'];b.guard('source_guards','Learner',table,keys,original)
                if 'progress_id' in data:data['progress_id']=symbols[data['progress_id']]
                if 'quiz_answer_id' in data:data['quiz_answer_id']='$quiz_answer:'+str(data['quiz_answer_id'])
                operation={'table':tagmap[table],'mode':'insert','data':data,'case':'N003'}
                if table==QUIZ_TABLES[0]:operation['symbol']='$quiz_answer:'+str(original['id'])
                b.operations.append(operation)
        for schema,table,ids in [('curriculum','quiz_questions',{r['question_ref'] for r in graph[QUIZ_TABLES[0]] if r['question_ref'] is not None}),('curriculum','quiz_answers',{r['answer_ref'] for r in graph[QUIZ_TABLES[2]] if r['answer_ref'] is not None})]:
            for ident in ids:
                for side,db in [('source_guards',b.p),('dev_guards',b.d)]:b.guard(side,schema,table,['id'],row(db,schema,table,['id'],[ident]))
        manifest={'audit':str(base),'investigation':str(f),'operations':b.operations,'owners':sorted(b.owners),'held':[],'extra_scope_sources':[],
            'absence_guards':b.absences,'native_candidates':native,'protected_scopes':scopes,'quiz_source_graph':{'progress_ids':graph_progress,'rows':graph}}
        for side,groups in b.guards.items():manifest[side]=[{'schema':s,'table':t,'keys':list(k),'rows':list(v.values())} for (s,t,k),v in groups.items()]
        counts=dict(Counter(r['table'] for r in b.operations));require(counts=={'submissions':3,'ksb':8,'progress':7,'quiz_answers':20,'quiz_correct':20},'Authorized scope differs')
        validate(manifest);verify_dev_guards(b.d,manifest);save(b.folder,'manifest.private.json',manifest)
        save(b.folder,'preview.json',{'status':'PASS_READ_ONLY_PREPARATION','operations':counts,'total':len(b.operations),'digest':digest(manifest),'database_writes':False})
        print(json.dumps({'folder':str(b.folder),'operations':counts,'digest':digest(manifest),'database_writes':False}),flush=True)
    finally:b.p.close();b.d.close()


if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','error':type(error).__name__,'guard':str(error) if isinstance(error,RuntimeError) else None,'sqlstate':getattr(error,'sqlstate',None)}),flush=True)
        raise SystemExit(1)
