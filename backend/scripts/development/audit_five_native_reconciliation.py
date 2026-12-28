"""Independent SELECT-only verification of the eight committed native inserts."""
import argparse
from collections import Counter
from pathlib import Path
import json
from psycopg.rows import tuple_row
from final_reconciliation_guard import connect,read,save,require,selected,verify_sources,digest
from sync_shared_native_progress import available
from prepare_final_reconciliation import row
from learner_api.ksb_definition_links import assigned_definition_ids


def main(folder):
    m=read(folder/'manifest.private.json');receipt=read(folder/'commit.json')
    require(receipt['status']=='PASS' and receipt['committed'] and receipt['digest']==digest(m),'Verified exact commit required')
    images=read(folder/'apply-postimages.private.json');require(Counter(r['table'] for r in images)=={'progress':5,'ksb':3},'Exact eight postimages required')
    verify_sources(m)
    d=connect('development');p=connect('production')
    mapping=[];preserved=[]
    try:
        for r in images:require(selected(d,r['table'],r['row'])==r['row'],'Committed postimage changed')
        candidates={r['record']['id']:r for r in m['native_candidates']}
        for r in images:
            if r['table']!='progress':continue
            target=r['row'];sid=target['source_payload']['production_native_restore']['source_progress_id'];source=candidates[sid]['record']
            require(target['actual_seconds'] is None,'Unexpected stored hour award')
            for field in source.keys()-{'id','learner_id','entry_order','ssot_created_at','ssot_updated_at','source_payload','plan_component_id'}:
                require(target.get(field)==source[field],'Source time/grade/history field differs')
            matches=d.execute('''SELECT id FROM "Learner".learner_progress_entries WHERE learner_id=%s
                AND source_payload #>> '{production_native_restore,source_progress_id}'=%s''',[target['learner_id'],str(sid)]).fetchall()
            require(matches==[{'id':target['id']}],'Duplicate native provenance')
            plan=d.execute('''SELECT m.learner_id FROM "Learner".learner_training_plan_components c
                JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id
                JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id WHERE c.id=%s''',[target['plan_component_id']]).fetchone()
            require(plan and plan['learner_id']==target['learner_id'],'Canonical plan owner mismatch')
            actual=[x['r'] for x in d.execute('SELECT to_jsonb(k) r FROM "Learner".ksb_learner_progress k WHERE progress_id=%s ORDER BY position',[target['id']])]
            source_children=[x['r'] for x in p.execute('SELECT to_jsonb(k) r FROM "Learner".learner_progress_ksbs k WHERE progress_id=%s ORDER BY position',[sid])]
            require(len(actual)==len(source_children),'Child population differs')
            require(len({x['standard_ksb_id'] for x in actual})==len(actual),'Duplicate KSB credit')
            for child,old in zip(actual,source_children):
                require(child['legacy_definition_snapshot']==old,'Source child snapshot mismatch')
                require(all(child[k]==old[k] for k in ('position','ksb_code','weight')),'KSB code/weight changed')
                with d.cursor(row_factory=tuple_row) as cur: definitions=assigned_definition_ids(cur,[target['learner_id']],[old])
                require(definitions.get((target['learner_id'],old['ksb_code'].strip().upper()))==child['standard_ksb_id'],'Assigned KSB identity differs')
            mapping.append({'source_progress_id':sid,'development_progress_id':target['id'],'learner_uuid':candidates[sid]['uuid'],'plan_component_id':target['plan_component_id'],'ksb_children':len(actual),'actual_seconds':None,'grade':target['grade'],'claimed_seconds':target['claimed_seconds'],'verified_seconds':target['verified_seconds']})
        require(not available(d,m['native_candidates'],{x['uuid']:{'id':x['owner']} for x in m['native_candidates']}),'Committed rows still classified as unrepresented')
        investigation=folder.parent/'remaining-reconciliation-investigation-20261227T113843329304Z'
        cases={r['case']:r for r in read(investigation/'CASE-REPORT.private.json')};original=read(investigation/'development-targeted.private.json')
        ordered=lambda values:sorted(json.dumps(x,sort_keys=True) for x in values)
        for case in ('K002','K008','K011','K023'):
            pid=cases[case]['record_identity']['development_progress_id'];before=[x for x in original['ksb'] if x['progress_id']==pid]
            current=[x['r'] for x in d.execute('SELECT to_jsonb(k) r FROM "Learner".ksb_learner_progress k WHERE progress_id=%s',[pid])]
            require(ordered(before)==ordered(current),'Preserved Dev mapping set changed');preserved.append({'case':case,'links':len(current)})
        review=Path(m['audit']);scope=read(review/'scope.private.json');old=read(review/'development-snapshot.private.json')
        subs={x['id']:x for x in old['submissions']}
        for c in scope['cases']:
            sid=c['record_identity'].get('submission_id')
            if sid:
                require(selected(d,'submissions',{'id':sid})==subs.get(sid),'Held submission or historical payload changed')
                if c['case'] in ('C005','C037','C051'):
                    require(not d.execute('SELECT 1 FROM "Learner".extra_activities WHERE source_reflection_id=%s',[sid]).fetchone(),'Held restoration changed')
            if c['case']=='HOURS01':
                pid=c['record_identity']['development_progress_id'];oldrow=next(x for x in old['full_progress'] if x['id']==pid)
                require(row(d,'Learner','learner_progress_entries',['id'],[pid])==oldrow,'HOURS01 changed')
        ext=scope['external'][0]['after'];identity=row(d,'Learner','learners',['uuid'],[ext['uuid']])
        require(all(identity[k]==ext[k] for k in ('programme_id','cohort_id','group_id')),'EXT-L001 changed')
        before=read(folder/'apply-protection.json');after=read(folder/'apply-independent-protection.json')
        protected=[k for k in before if 'signature' in k or 'signoff' in k or 'finalization' in k]
        require(all(before[k]==after[k] for k in protected),'Signed history fingerprint changed')
        result={'status':'PASS','operations':8,'native_progress':5,'ksb_children':3,'exact_postimages':8,'duplicate_provenance':0,'duplicate_ksb_definitions':0,'stored_actual_seconds_added':0,'native_actual_seconds_remain_null':True,'preserved_dev_mapping_sets':4,'preserved_dev_mapping_links':sum(r['links'] for r in preserved),'held_cases':'UNCHANGED','EXT-L001':'UNCHANGED','signed_history_tables':{k:before[k] for k in protected},'source_revalidated':True,'database_writes':False,'acceptance':'OPEN; separate Overall investigation and historical blockers remain'}
        save(folder,'independent-mapping.private.json',mapping);save(folder,'preserved-mapping-sets.json',preserved);save(folder,'independent-audit.json',result)
        print(json.dumps(result),flush=True)
    finally:p.close();d.close()


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path)
    try:main(ap.parse_args().folder)
    except Exception as e:
        print(json.dumps({'status':'BLOCKED','error':type(e).__name__,'guard':str(e) if isinstance(e,RuntimeError) else None,'sqlstate':getattr(e,'sqlstate',None)}),flush=True)
        raise SystemExit(1)
