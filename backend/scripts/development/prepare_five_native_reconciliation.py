"""Read-only preparation of the five specifically approved native records."""
import argparse
import json
from collections import Counter
from pathlib import Path
from psycopg.rows import tuple_row
from final_reconciliation_guard import read, save, require, digest, validate, verify_dev_guards
from prepare_final_reconciliation import Builder, row, columns
from learner_api.ksb_definition_links import assigned_definition_ids


def main(review):
    items = read(review/'new-source-verification.private.json')
    require(len(items)==5 and sum(len(x['source_ksb_children']) for x in items)==3, 'Exact five/three scope required')
    b=Builder(review,'five-native-reconciliation')
    scopes=[]; native=[]; findings=[]
    try:
        for item in items:
            case=item['case']; source=row(b.p,'Learner','learner_progress_entries',['id'],[item['source']['id']])
            require(source==item['source'], 'Previously verified source changed')
            po,owner=b.owner(item['learner_uuid'])
            require(source['learner_id']==po['id'], 'Source ownership differs')
            require(source['accepted'] and not source['deleted_at'] and source['actual_seconds'] is None, 'Native eligibility differs')
            require(not source['source_system'] and not source['source_activity_id'] and not source.get('monthly_target_id') and not source.get('plan_component_id'), 'Native lineage requires separate investigation')
            require(source['kind'] in ('video','component') and not source.get('quiz_ref') and source['component_type']!='live_session', 'Scope exceeds verified native types')
            plans=b.d.execute('''SELECT c.id FROM "Learner".learner_training_plan_components c
                JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id
                JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id
                WHERE m.learner_id=%s AND c.curriculum_component_id=%s
                AND c.retired_at IS NULL AND m.retired_at IS NULL''',[owner['id'],source['component_ref']]).fetchall()
            require(len(plans)==1 and plans[0]['id']==item['owned_plans'][0]['id'], 'Owned plan changed or ambiguous')
            plan=row(b.d,'Learner','learner_training_plan_components',['id'],[plans[0]['id']])
            week=row(b.d,'Learner','learner_training_plan_weeks',['id'],[plan['plan_week_id']])
            module=row(b.d,'Learner','learner_training_plan_modules',['id'],[week['plan_module_id']])
            component=row(b.d,'curriculum','components',['id'],[source['component_ref']])
            require(module['learner_id']==owner['id'] and component['status']=='active', 'Plan ownership/status differs')
            for schema,table,value in [('Learner','learner_training_plan_components',plan),('Learner','learner_training_plan_weeks',week),('Learner','learner_training_plan_modules',module),('curriculum','components',component)]:
                b.guard('dev_guards',schema,table,['id'],value)
            months={str(source[k])[:7] for k in ('submitted_at','declared_completed_at','reporting_started_at','reporting_ended_at','reporting_month') if source.get(k)}
            require(months and months==set(item['months']), 'Reporting month set changed')
            for month in sorted(months): scopes.append({'key':len(scopes)+1,'case':case,'learner_id':owner['id'],'report_month':month})
            symbol='$progress:'+str(source['id'])
            target={k:v for k,v in source.items() if k in columns(b.d,'learner_progress_entries') and k not in ('id','learner_id','entry_order','ssot_created_at','ssot_updated_at')}
            target.update(learner_id=owner['id'],entry_order='$next_entry_order',plan_component_id=plan['id'])
            target['source_payload']={**(source.get('source_payload') or {}),'production_native_restore':{'actor':b.folder.name,'source_progress_id':source['id'],'source_entry_order':source['entry_order'],'source_fingerprint':digest(source)}}
            b.operations.append({'table':'progress','mode':'insert','symbol':symbol,'data':target,'case':case})
            b.guard('source_guards','Learner','learner_progress_entries',['id'],source)
            native.append({'uuid':item['learner_uuid'],'owner':owner['id'],'record':source})
            children=[x['r'] for x in b.p.execute('SELECT to_jsonb(t) r FROM "Learner".learner_progress_ksbs t WHERE progress_id=%s ORDER BY position',[source['id']])]
            require(children==sorted(item['source_ksb_children'],key=lambda x:x['position']), 'Source child population changed')
            require(len({x['ksb_code'].strip().upper() for x in children})==len(children), 'Repeated source KSB code')
            for child in children:
                with b.d.cursor(row_factory=tuple_row) as cur: definitions=assigned_definition_ids(cur,[owner['id']],[child])
                definition=definitions.get((owner['id'],child['ksb_code'].strip().upper()))
                require(definition is not None, 'Assigned KSB ambiguous')
                b.guard('dev_guards','curriculum','ksb_standard_definitions',['id'],row(b.d,'curriculum','ksb_standard_definitions',['id'],[definition]))
                data={k:child[k] for k in ('position','ksb_code','weight')}
                data.update({k:child.get(k) or '' for k in ('ksb_description','source_type','source_id','classification','weight_class')})
                data.update(progress_id=symbol,standard_ksb_id=definition,legacy_definition_snapshot=child,is_excluded=False)
                b.operations.append({'table':'ksb','mode':'insert','data':data,'owner':owner['id'],'case':case})
                b.guard('source_guards','Learner','learner_progress_ksbs',['progress_id','position'],child)
            findings.append({'case':case,'learner_uuid':item['learner_uuid'],'source_id':source['id'],'owner_id':owner['id'],'plan_component_id':plan['id'],'source_children':len(children),'months':sorted(months),'source_unchanged':True})
        manifest={'audit':str(review),'operations':b.operations,'owners':sorted(b.owners),'held':[], 'extra_scope_sources':[], 'absence_guards':[], 'native_candidates':native,'protected_scopes':scopes}
        for side,groups in b.guards.items(): manifest[side]=[{'schema':s,'table':t,'keys':list(k),'rows':list(v.values())} for (s,t,k),v in groups.items()]
        require(Counter(x['table'] for x in b.operations)=={'progress':5,'ksb':3}, 'Exact eight operations required')
        validate(manifest);verify_dev_guards(b.d,manifest)
        save(b.folder,'manifest.private.json',manifest);save(b.folder,'revalidation.private.json',findings)
        preview={'status':'PASS_READ_ONLY_REVALIDATION','folder':str(b.folder),'operations':8,'progress':5,'ksb':3,'digest':digest(manifest),'database_writes':False}
        save(b.folder,'preview.json',preview);print(json.dumps(preview),flush=True)
    finally:b.p.close();b.d.close()


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('review',type=Path)
    try:main(ap.parse_args().review)
    except Exception as e:
        print(json.dumps({'status':'BLOCKED','error':type(e).__name__,'guard':str(e) if isinstance(e,RuntimeError) else None,'sqlstate':getattr(e,'sqlstate',None)}),flush=True)
        raise SystemExit(1)
