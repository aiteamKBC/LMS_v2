"""Independent read-only verification of the follow-up and preserved decisions."""
import argparse
from collections import Counter
from decimal import Decimal
from pathlib import Path
import json
from psycopg import sql
from final_reconciliation_guard import connect, read, save, require, selected, TABLES
from sync_shared_native_progress import quiz_graph, QUIZ_TABLES, question_definitions, quiz_definitions


def ordered(rows):
    return sorted(json.dumps(r,sort_keys=True) for r in rows)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('repair',type=Path);ap.add_argument('census',type=Path);args=ap.parse_args();f=args.repair
    m=read(f/'manifest.private.json');receipt=read(f/'commit.json');require(receipt['status']=='PASS' and receipt['committed'],'Verified commit required')
    census=read(args.census/'summary.json');require(census['shared_learners']==538 and census['source_population']==1932,'Unexpected census population')
    require(all(census[k]==0 for k in ['postimage_failures','old_development_submissions_changed','source_submissions_changed','prior_77_evidence_failures','six_unresolved_ksb_cases_changed']),'Census preservation failure')
    require(census['authorized_previous_ksb_cases_resolved']==2 and census['authorized_previous_ksb_links_restored']==3,'Historical KSB resolution mismatch')
    investigation=Path(m['investigation']);cases={r['case']:r for r in read(investigation/'CASE-REPORT.private.json')};original=read(investigation/'development-targeted.private.json')
    p,d=connect('production'),connect('development')
    try:
        images=read(f/'apply-postimages.private.json');require(len(images)==58,'Unexpected postimage population')
        for r in images:require(selected(d,r['table'],r['row'])==r['row'],'Follow-up postimage changed')
        native=[];progress_map={};case_map={r['record']['id']:r for r in m['native_candidates']}
        for r in images:
            if r['table']!='progress':continue
            actual=r['row'];sid=actual['source_payload']['production_native_restore']['source_progress_id'];progress_map[sid]=actual['id'];source=case_map[sid]['record']
            require(actual['actual_seconds'] is None,'Native replay materialized additional actual credit')
            for k in ('kind','component_ref','quiz_ref','submitted_at','declared_completed_at','claimed_seconds','verified_seconds','grade','passed','achieved_score','total_score','time_tracking_source','accepted'):
                require(actual.get(k)==source.get(k),'Native time, grade or identity differs')
            duplicates=d.execute('''SELECT id FROM "Learner".learner_progress_entries WHERE learner_id=%s AND source_payload #>> '{production_native_restore,source_progress_id}'=%s''',[actual['learner_id'],str(sid)]).fetchall();require(len(duplicates)==1 and duplicates[0]['id']==actual['id'],'Duplicate native source provenance')
            owned=d.execute('''SELECT m.learner_id FROM "Learner".learner_training_plan_components c JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id WHERE c.id=%s''',[actual['plan_component_id']]).fetchone();require(owned and owned['learner_id']==actual['learner_id'],'Native plan ownership mismatch')
            native.append({'source_id':sid,'development_id':actual['id'],'owner_uuid':case_map[sid]['uuid'],'kind':actual['kind'],'grade':actual['grade'],'actual_seconds':actual['actual_seconds'],'claimed_seconds':actual['claimed_seconds'],'verified_seconds':actual['verified_seconds'],'plan_component_id':actual['plan_component_id']})
        require(len(native)==7,'Seven exact native restorations required')
        source_graph=quiz_graph(p,m['quiz_source_graph']['progress_ids']);require(source_graph==m['quiz_source_graph']['rows'],'Source quiz history changed')
        target_graph=quiz_graph(d,[progress_map[i] for i in m['quiz_source_graph']['progress_ids']]);reverse={v:k for k,v in progress_map.items()}
        source_answer_ids={(r['progress_id'],r['position']):r['id'] for r in source_graph[QUIZ_TABLES[0]]}
        answer_reverse={r['id']:source_answer_ids[(reverse[r['progress_id']],r['position'])] for r in target_graph[QUIZ_TABLES[0]]}
        normalized={}
        for table,records in target_graph.items():
            normalized[table]=[]
            for r in records:
                v=dict(r)
                if table==QUIZ_TABLES[0]:v['id']=answer_reverse[v['id']]
                if 'progress_id' in v:v['progress_id']=reverse[v['progress_id']]
                if 'quiz_answer_id' in v:v['quiz_answer_id']=answer_reverse[v['quiz_answer_id']]
                normalized[table].append(v)
            require(ordered(normalized[table])==ordered(source_graph[table]),'Quiz answer/grade history differs after identity mapping')
        require(quiz_definitions(p,['4857'])==quiz_definitions(d,['4857'],True) and question_definitions(p,source_graph)==question_definitions(d,source_graph),'Quiz definitions changed')
        preserved=[]
        for case in ('K002','K008','K011','K023'):
            pid=cases[case]['record_identity']['development_progress_id'];before=[r for r in original['ksb'] if r['progress_id']==pid];now=[r['r'] for r in d.execute('SELECT to_jsonb(t) r FROM "Learner".ksb_learner_progress t WHERE progress_id=%s',[pid])];require(ordered(before)==ordered(now),'Preserved Dev KSB set changed');preserved.append({'case':case,'progress_id':pid,'links':len(now)})
        blocked=[]
        for case in ('C005','C037','C051'):
            sid=cases[case]['record_identity']['submission_id'];require(selected(d,'submissions',{'id':sid}) is None,'Blocked submission was changed');require(not d.execute('SELECT 1 FROM "Learner".extra_activities WHERE source_reflection_id=%s',[sid]).fetchone(),'Blocked extra was changed');blocked.append(case)
        prior=investigation.parent/'final-learning-postcommit-20261227T114315964698Z'
        require(read(prior/'external-learner-relationship-changes.private.json')==read(args.census/'external-learner-relationship-changes.private.json'),'EXT-L001 or another original owner changed')
        counts={}
        for env,db in [('production',p),('development',d)]:
            counts[env]={}
            for tag,(schema,table,keys) in TABLES.items():
                if env=='production' and tag=='ksb':table='learner_progress_ksbs'
                counts[env][tag]={'table':schema+'.'+table,'count':db.execute(sql.SQL('SELECT count(*) n FROM {}').format(sql.Identifier(schema,table))).fetchone()['n']}
        before=read(f/'before-table-counts.json');changes={tag:counts['development'][tag]['count']-v['count'] for tag,v in before['development'].items()}
        require(changes=={'submissions':3,'extras':0,'evidence':0,'ksb':8,'progress':7,'quiz_answers':20,'quiz_correct':20,'quiz_chosen':0,'quiz_grades':0},'Unexpected full-table count delta')
        summary={'status':'PASS_SCOPED_CORRECTIONS','workstream':'OPEN; acceptance BLOCKED','shared_learners':538,'source_submissions':1932,
            'submission_restorations':3,'historical_ksb_links':3,'native_progress_restorations':7,'native_ksb_children':5,
            'quiz_answer_rows':20,'quiz_correct_answer_rows':20,'grade_corrections_added':0,
            'preserved_dev_ksb_sets':len(preserved),'preserved_dev_ksb_links':sum(r['links'] for r in preserved),
            'blocked_restorations_untouched':blocked,'EXT-L001':'UNCHANGED_BLOCKED',
            'native_actual_seconds_remain_null':True,'native_claimed_seconds':str(sum(Decimal(str(r['claimed_seconds'] or 0)) for r in native)),
            'native_verified_seconds':str(sum(Decimal(str(r['verified_seconds'] or 0)) for r in native)),
            'hours_qualification':'Claimed and verified input fields are preserved, not added together or substituted for full dashboard OTJ totals.',
            'development_table_deltas':changes,'production_table_deltas':{tag:counts['production'][tag]['count']-v['count'] for tag,v in before['production'].items()},
            'independent_census':str(args.census),'database_writes':False}
        save(f,'independent-native-mapping.private.json',native);save(f,'independent-quiz-graph.private.json',{'source':source_graph,'development':target_graph,'normalized_development':normalized})
        save(f,'independent-preserved-ksb-sets.private.json',preserved);save(f,'after-table-counts.json',counts);save(f,'independent-followup-audit.json',summary)
        print(json.dumps(summary),flush=True)
    finally:p.close();d.close()


if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','error':type(error).__name__,'guard':str(error) if isinstance(error,RuntimeError) else None,'sqlstate':getattr(error,'sqlstate',None)}),flush=True)
        raise SystemExit(1)
