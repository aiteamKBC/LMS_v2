"""Offline private execution, learner impact and held-case report assembly."""
import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from final_reconciliation_guard import read,save,require


def export(folder,name,records):
    save(folder,name+'.private.json',records)
    with (folder/(name+'.private.csv')).open('w',encoding='utf-8-sig',newline='') as out:
        fields=list(dict.fromkeys(k for x in records for k in x));w=csv.DictWriter(out,fieldnames=fields);w.writeheader()
        w.writerows({k:json.dumps(v,default=str) if isinstance(v,(dict,list)) else v for k,v in x.items()} for x in records)


def main(repair,overall,census):
    m=read(repair/'manifest.private.json');check=read(repair/'independent-audit.json');require(check['status']=='PASS','Independent correction verification required')
    summary=read(census/'summary.json')
    require(summary['shared_learners']==538 and all(summary[k]==0 for k in ('postimage_failures','old_development_submissions_changed','source_submissions_changed','prior_77_evidence_failures','six_unresolved_ksb_cases_changed')),'Census preservation failure')
    mapping=read(repair/'independent-mapping.private.json');ops=m['operations'];names={r['source']['id']:r for r in read(Path(m['audit'])/'new-source-verification.private.json')}
    execution=[]
    for r in mapping:
        original=names[r['source_progress_id']];case=original['case']
        execution.append({'case':case,'learner_uuid':r['learner_uuid'],'learner_name':original['learner_name'],'table':'learner_progress_entries','source_id':r['source_progress_id'],'development_id':r['development_progress_id'],'status':'COMMITTED_AND_INDEPENDENTLY_VERIFIED','source_authority':'Verified Production native event; Dev canonical owner/plan and assigned KSB standard retained','details':r})
        children=[x['row'] for x in read(repair/'apply-postimages.private.json') if x['table']=='ksb' and x['row']['progress_id']==r['development_progress_id']]
        for child in children:
            execution.append({'case':case+'-KSB-'+str(child['position']),'learner_uuid':r['learner_uuid'],'learner_name':original['learner_name'],'table':'ksb_learner_progress','source_id':{'progress_id':r['source_progress_id'],'position':child['position']},'development_id':{'progress_id':child['progress_id'],'position':child['position']},'status':'COMMITTED_AND_INDEPENDENTLY_VERIFIED','source_authority':'Production selected code/weight; uniquely resolved learner-assigned Dev standard','details':child})
    require(len(execution)==8,'Execution coverage mismatch');export(repair,'EXECUTION-RECORDS',execution)
    text=['# Eight committed corrections','', 'Rehearsal, commit and independent verification: PASS. Production read-only. No deployment.','']
    for r in execution:text+=['## '+r['case'],'','Learner: '+r['learner_name']+'; UUID: '+r['learner_uuid'],'','Source: `'+json.dumps(r['source_id'])+'`; Dev: `'+json.dumps(r['development_id'])+'`','',r['source_authority'], '']
    (repair/'EXECUTION-RECORDS.private.md').write_text('\n'.join(text),encoding='utf-8')
    gs=read(overall/'ten-case-baseline.private.json');impacts={x['case']:x for x in read(overall/'per-group-overall-impact.private.json')};registers=read(overall/'ten-case-register-investigation.private.json');revisions=read(overall/'ten-case-revisions.private.json');decisions=[]
    for g in gs:
        case=g['case'];regs=[x for x in registers if x['case']==case]
        if case=='RK123':
            finding='New evidence: both environments contain an approved manual revision to 3300 seconds, based on media duration (previous 0.79 hours; proposed 0.9167 hours). Approval has not been removed. This supports the journal amount. It does not decide whether the separate 1200-second import is additional study.'
            cause='A manually approved journal duration and a separate legacy import share a typed historical route. The historical-only alias itself awards no additional time; equivalence/additivity of the two active awards remains undecided.'
            resolution='Preserve the approved 3300 seconds. Obtain an explicit allocation decision for the 1200-second import using source event/attempt evidence and signed-period context. Do not replace the approved journal amount with imported time.'
            authority='Both environments support the approved 3300-second journal quantity. Neither establishes whether the 1200-second import is additional.'
        elif case=='RK168':
            finding='New evidence: activity revisions in both environments identify cohort_lms_recovery and its source mirror as the cause of the March-to-September reporting move. The existing 540 seconds was retained while September 11 start/end timestamps were added. The other imported award is 1131 seconds.'
            cause='Historical cohort recovery changed allocation metadata and basis, while the journal retained its March activity date. This is documented migration lineage, not a newly missing record; event equivalence and approval of reporting placement remain unproven.'
            resolution='Preserve 540 and 1131 seconds and the revision trail. Obtain approval for whether these are distinct study events and for the reporting-month authority. Do not sum aliases as new awards or move signed-month history based on current dates alone.'
            authority='Both environments agree on saved quantities and recovery lineage. Correct allocation requires the historical recovery/approval decision.'
        else:
            finding='Original event reference and activity identity remain absent in both databases. Numeric source_id links resolve to imported journal sources, with no recovered original reference. No targeted revision recovered an event identity.'
            if case=='RK055':finding+=' A same-learner/date legacy attendance register exists for three hours, mirrored into audit tables; it does not establish whether the 2744- and 2700-second journal rows represent separate intervals.'
            elif case=='RK053':finding+=' Both assignment rows have zero stored seconds. A same-date attendance register is not assignment-attempt evidence.'
            else:finding+=' No attendance register was recovered for the exact owner/date from the inspected legacy, manual, combined or current attendance sources (including the available Production backup).'
            cause='The recovered journal import preserves separate rows but lacks the original event/interval identity needed to distinguish distinct sessions from repeated entry.'
            resolution='Obtain original attendance intervals/register IDs or assignment-attempt evidence. Keep both historical rows and current signed allocations unchanged. If equivalence is proved, approve a single credit allocation with preserved aliases/history; do not deduplicate by title or similar duration.'
            if case in ('RK053','RK241'):resolution+=' There is no demonstrated double positive-hour award in this group.'
            authority='Dev and Production agree on saved evidence; neither is sufficient event authority for deduplication.'
        now={j['id']:j for j in read(overall/'development-ten-case-journals.private.json')}
        unchanged=all(now[j['id']]==j for j in g['journal_event_records'])
        decisions.append({'case':case,'learner_uuid':g['learner_uuid'],'learner_name':g['learner_name'],'progress_ids':g['progress_ids'],'status':'BLOCKED_EVENT_OR_ALLOCATION_DECISION_UNCHANGED','exact_impact':impacts[case],'finding':finding,'root_cause':cause,'correct_environment':authority,'recommended_resolution':resolution,'journal_rows_unchanged_from_review':unchanged,'register_counts':[{ 'environment':r['environment'],'tables':{k:len(v) for k,v in r['registers'].items()}} for r in regs],'evidence':['ten-case-register-investigation.private.json','ten-case-revisions.private.json','ten-case-sources.private.json','per-record-overall-impact.private.json']})
    export(overall,'TEN-CASE-DECISIONS',decisions)
    text=['# Ten event/allocation decisions','', 'Read-only. No historical records or calculation logic changed.','']
    for x in decisions:text+=['## '+x['case'],'','Learner: '+x['learner_name']+'; UUID: '+x['learner_uuid'],'','Progress IDs: `'+json.dumps(x['progress_ids'])+'`','',x['finding'],'','Root cause: '+x['root_cause'],'','Authority: '+x['correct_environment'],'','Resolution: '+x['recommended_resolution'],'','Withheld known seconds: '+x['exact_impact']['withheld_known_seconds'],'']
    (overall/'TEN-CASE-DECISIONS.private.md').write_text('\n'.join(text),encoding='utf-8')
    learners=read(overall/'per-learner-overall-impact.private.json');text=['# Exact per-learner Overall impact','', 'Snapshot: see connection timestamps. These are stored-ledger reader results, not authenticated UI results. Known withheld seconds are exact; unknown durations are not zero. No hypothetical amount is an approved correction.','', '| Learner / UUID | Groups | Current known seconds | Legitimate-group known seconds withheld | Unresolved-group known seconds withheld | Group rows with unknown duration |','|---|---:|---:|---:|---:|---:|']
    for r in learners:text.append('| '+r['learner_name'].replace('|','/')+' / '+r['learner_uuid']+' | '+str(r['groups'])+' | '+r['reader_result']['known_actual_seconds']+' | '+r['withheld_legitimate_known_seconds']+' | '+r['withheld_unresolved_known_seconds']+' | '+str(r['unknown_legitimate_duration_rows']+r['unknown_unresolved_duration_rows'])+' |')
    text+=['','All 113 current `actual_hours` values are null with status partial. JSON/CSV include each learner’s month/scope breakdown, all reader issues, source coverage, and the canonical-alias-only diagnostic. The five restored records belong to a different learner and do not change this population.','']
    (overall/'PER-LEARNER-IMPACT.private.md').write_text('\n'.join(text),encoding='utf-8')
    result={'execution':'PASS','rehearsal':'PASS_ROLLBACK_VERIFIED','independent_commit_audit':'PASS','corrections':8,'census':str(census),'shared_learners':538,'overall_groups':321,'overall_learners':113,'ten_cases_unresolved':10,'RK221':'2700 ledger seconds vs 2698 segment seconds; source quantity agrees; allocation decision remains','workstream':'OPEN; final acceptance BLOCKED','production_writes':False,'deployment':False}
    save(repair,'final-report-summary.json',result);print(json.dumps(result),flush=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('repair',type=Path);ap.add_argument('overall',type=Path);ap.add_argument('census',type=Path);a=ap.parse_args();main(a.repair,a.overall,a.census)
