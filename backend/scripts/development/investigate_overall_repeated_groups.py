"""Read-only exact Overall reader replay and bounded collision diagnostics.

Extracts the actual SQL literal and pure calculation without Django startup.
Counterfactuals are offline diagnostics, never data/logic changes or awards.
"""
import argparse
import ast
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from psycopg.rows import tuple_row
from psycopg import sql
from final_reconciliation_guard import connect, read, save, require, ROOT
from restore_production_plan_coverage import secure_folder
from reconciliation_projection_readonly import load_overall_projection


def overall_query():
    path=ROOT/'backend/learner_api/canonical_learning.py'
    tree=ast.parse(path.read_text(encoding='utf-8'))
    function=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='overall_facts_for')
    calls=[n for n in ast.walk(function) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='execute']
    require(len(calls)==1 and isinstance(calls[0].args[0],ast.Constant),'Overall SQL extraction ambiguous')
    return calls[0].args[0].value,hashlib.sha256(path.read_bytes()).hexdigest()


def export(folder,name,records):
    save(folder,name+'.private.json',records)
    if records:
        with (folder/(name+'.private.csv')).open('w',encoding='utf-8-sig',newline='') as out:
            fields=list(dict.fromkeys(k for r in records for k in r));w=csv.DictWriter(out,fieldnames=fields);w.writeheader()
            w.writerows({k:json.dumps(v,default=str) if isinstance(v,(dict,list)) else v for k,v in r.items()} for r in records)


def capture(review,folder=None):
    folder=folder or secure_folder('overall-repeated-groups')
    groups=read(review/'REPEATED-KEY-DECISIONS.private.json');require(len(groups)==321,'Expected 321 groups')
    byowner=defaultdict(list)
    for g in groups:byowner[g['learner_id']].append(g)
    rules,hashes=load_overall_projection();query,query_hash=overall_query()
    save(folder,'reader-source-hashes.json',{'pure_functions':hashes,'canonical_learning_sql_sha256':query_hash})
    p=connect('production');d=connect('development')
    learner_results=[];group_results=[];row_results=[];facts={};coverage={}
    try:
        for env,db in [('development',d),('production',p)]:
            save(folder,env+'-connection.json',db.execute("SELECT current_database() database,current_setting('neon.branch_id',true) branch,current_setting('transaction_read_only') read_only,transaction_timestamp() snapshot_started").fetchone())
        owners=d.execute('SELECT id,uuid::text,full_name,aptem_id,enrolment_id FROM ONLY "Learner".learners WHERE id=ANY(%s)',[sorted(byowner)]).fetchall()
        require(len(owners)==len(byowner),'Owner missing')
        save(folder,'owners.private.json',owners)
        for index,owner in enumerate(owners,1):
            oid=owner['id']
            with d.cursor(row_factory=tuple_row) as cur:
                cur.execute(query,[oid,oid,oid]);records,sources,completions=cur.fetchone()
            if isinstance(records,str):records=json.loads(records)
            cov={'unrepresented_sources':int(sources),'unrepresented_completions':int(completions)}
            facts[oid]=records;coverage[oid]=cov
            save(folder,'owner-'+str(oid)+'.private.json',{'owner':owner,'records':records,'coverage':cov})
            baseline=rules['project_overall'](oid,records,**cov)
            indexrows={r['id']:r for r in records};eligible={r['id']:r for r in records if r['accepted'] is True}
            aliases=defaultdict(set);malformed=[]
            for r in eligible.values():
                try:
                    for key in rules['ledger_identity_keys'](oid,r):aliases[key].add(r['id'])
                except (ValueError,TypeError,KeyError):malformed.append(r['id'])
            collisions={k:v for k,v in aliases.items() if len(v)>1};conflicts=set().union(*collisions.values()) if collisions else set()
            legitimate_ids=set(); amounts=Counter();unknown=Counter();months=defaultdict(lambda:Counter());scope_seconds=Counter()
            for g in byowner[oid]:
                require(all(i in eligible for i in g['progress_ids']),'Group membership/eligibility changed')
                current=[indexrows[i] for i in g['progress_ids']]
                require(all(r['canonical_activity_key']==g['canonical_activity_key'] for r in current),'Canonical key changed')
                label='legitimate' if g['decision']=='INTENTIONAL_HISTORY_NO_DATA_CORRECTION' else 'unresolved'
                if label=='legitimate':legitimate_ids.update(g['progress_ids'])
                sums=Decimal(0);missing=0;issues=Counter();monthly=Counter()
                for r in current:
                    require(r['id'] in conflicts,'Expected group not withheld')
                    seconds,parts,issue=rules['stored_overall_allocation'](r)
                    scope='free' if rules['is_free_course_record'](r) else 'programme'
                    if seconds is not None:
                        sums+=seconds;scope_seconds[label+'_'+scope]+=seconds
                        if issue:months['UNATTRIBUTED'][label]+=seconds
                        else:
                            for month,value in parts:months[month][label]+=value;monthly[month]+=value
                    else:missing+=1
                    if issue:issues[issue]+=1
                    row_results.append({'case':g['case'],'learner_uuid':owner['uuid'],'progress_id':r['id'],'decision':g['decision'],'stored_seconds':r['actual_seconds'],'withheld_known_seconds':str(seconds) if seconds is not None else None,'allocation_issue':issue,'scope':scope,'allocations':parts,'colliding_aliases':[{'key':k,'progress_ids':sorted(v)} for k,v in collisions.items() if r['id'] in v]})
                amounts[label]+=sums;unknown[label]+=missing
                group_results.append({'case':g['case'],'learner_uuid':owner['uuid'],'learner_name':owner['full_name'],'progress_ids':g['progress_ids'],'decision':g['decision'],'withheld_known_seconds':str(sums),'withheld_known_hours':str(sums/3600),'unknown_duration_rows':missing,'allocation_issues':dict(issues),'month_seconds':dict(monthly),'prior_findings':g['finding'],'prior_recommendation':g['recommended_resolution']})
            # Remove only canonical aliases for the 311 explained groups, in memory.
            # Source/activity aliases remain and may still cause collisions.
            original=rules['ledger_identity_keys']
            def diagnostic_keys(owner_id,record):
                keys=original(owner_id,record)
                return {k for k in keys if not (record['id'] in legitimate_ids and json.loads(k)[1]=='canonical')}
            rules['ledger_identity_keys']=diagnostic_keys
            try:canonical_only=rules['project_overall'](oid,records,**cov)
            finally:rules['ledger_identity_keys']=original
            known=Decimal(baseline['known_actual_seconds'])
            learner_results.append({'learner_id':oid,'learner_uuid':owner['uuid'],'learner_name':owner['full_name'],'groups':len(byowner[oid]),'legitimate_groups':sum(g['decision']=='INTENTIONAL_HISTORY_NO_DATA_CORRECTION' for g in byowner[oid]),'unresolved_groups':sum(g['decision']!='INTENTIONAL_HISTORY_NO_DATA_CORRECTION' for g in byowner[oid]),'reader_result':baseline,'coverage':cov,'withheld_legitimate_known_seconds':str(amounts['legitimate']),'withheld_legitimate_known_hours':str(Decimal(amounts['legitimate'])/3600),'withheld_unresolved_known_seconds':str(amounts['unresolved']),'withheld_unresolved_known_hours':str(Decimal(amounts['unresolved'])/3600),'unknown_legitimate_duration_rows':unknown['legitimate'],'unknown_unresolved_duration_rows':unknown['unresolved'],'scope_seconds':dict(scope_seconds),'withheld_month_seconds':dict(months),'canonical_alias_only_diagnostic':canonical_only,'canonical_alias_only_known_seconds_delta':str(Decimal(canonical_only['known_actual_seconds'])-known),'known_subtotal_plus_legitimate_stored_seconds_diagnostic':str(known+amounts['legitimate']),'impact_qualification':'Exact omitted persisted known seconds; unknown durations are not zero. Diagnostic addition is not an approved award or complete learner total.'})
            if index%15==0:print(json.dumps({'stage':'overall_owner_replay','completed':index,'total':len(owners)}),flush=True)
        # Fresh ten-case source evidence, preserving original event ownership.
        held=[g for g in groups if g['decision']!='INTENTIONAL_HISTORY_NO_DATA_CORRECTION'];ids=sorted({i for g in held for i in g['progress_ids']})
        journals=sorted({j['id'] for g in held for j in g.get('journal_event_records',[])})
        for env,db in [('development',d),('production',p)]:
            values=[r['r'] for r in db.execute('SELECT to_jsonb(t) r FROM "Learner".learner_journal_rows t WHERE id=ANY(%s) ORDER BY id',[journals])]
            save(folder,env+'-ten-case-journals.private.json',values)
            table_names=db.execute("SELECT table_schema,table_name FROM information_schema.tables WHERE table_type='BASE TABLE' AND table_name ILIKE '%%attendance%%' ORDER BY 1,2").fetchall()
            save(folder,env+'-attendance-tables.json',table_names)
        full=[r['r'] for r in d.execute('SELECT to_jsonb(t) r FROM "Learner".learner_progress_entries t WHERE id=ANY(%s)',[ids])]
        save(folder,'ten-case-progress.private.json',full)
        source_rows=[r['r'] for r in d.execute('SELECT to_jsonb(t) r FROM "Learner".learner_activity_sources t WHERE canonical_progress_id=ANY(%s)',[ids])]
        save(folder,'ten-case-sources.private.json',source_rows)
        save(folder,'ten-case-baseline.private.json',held)
        current=d.execute('''SELECT learner_id,canonical_activity_key,array_agg(id ORDER BY id) progress_ids FROM "Learner".learner_progress_entries
            WHERE learner_id=ANY(%s) AND accepted AND deleted_at IS NULL AND coalesce(canonical_activity_key,'')<>''
            GROUP BY learner_id,canonical_activity_key HAVING count(*)>1 ORDER BY 1,2''',[sorted(byowner)]).fetchall()
        wanted=sorted([{'learner_id':g['learner_id'],'canonical_activity_key':g['canonical_activity_key'],'progress_ids':g['progress_ids']} for g in groups],key=lambda x:(x['learner_id'],x['canonical_activity_key']))
        save(folder,'group-continuity.json',{'unchanged':current==wanted,'current_groups':len(current),'reviewed_groups':321})
        require(current==wanted,'Repeated group population changed')
        export(folder,'per-learner-overall-impact',learner_results);export(folder,'per-group-overall-impact',group_results);export(folder,'per-record-overall-impact',row_results)
        summary={'folder':str(folder),'captured_at':datetime.now(timezone.utc).isoformat(),'groups':321,'learners':len(learner_results),'rows':len(row_results),'legitimate_groups':311,'unresolved_groups':10,'withheld_legitimate_known_seconds':str(sum(Decimal(r['withheld_legitimate_known_seconds']) for r in learner_results)),'withheld_unresolved_known_seconds':str(sum(Decimal(r['withheld_unresolved_known_seconds']) for r in learner_results)),'unknown_legitimate_duration_rows':sum(r['unknown_legitimate_duration_rows'] for r in learner_results),'unknown_unresolved_duration_rows':sum(r['unknown_unresolved_duration_rows'] for r in learner_results),'canonical_alias_only_known_seconds_delta':str(sum(Decimal(r['canonical_alias_only_known_seconds_delta']) for r in learner_results)),'reader_statuses':dict(Counter(r['reader_result']['status'] for r in learner_results)),'database_writes':False,'authenticated_api':'NOT RUN','acceptance':'BLOCKED'}
        save(folder,'summary.json',summary);print(json.dumps(summary),flush=True)
    finally:p.close();d.close()


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('review',type=Path)
    try:capture(ap.parse_args().review)
    except Exception as e:
        print(json.dumps({'status':'BLOCKED','error':type(e).__name__,'guard':str(e) if isinstance(e,RuntimeError) else None,'sqlstate':getattr(e,'sqlstate',None)}),flush=True)
        raise SystemExit(1)
