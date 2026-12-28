"""Create private actionable reports from immutable read-only evidence files."""
import argparse
from collections import Counter,defaultdict
import csv
import hashlib
import json
from pathlib import Path
from final_reconciliation_guard import read,save,require


def write_reports(folder,name,records):
    save(folder,name+'.private.json',records)
    fields=list(dict.fromkeys(k for r in records for k in r))
    with (folder/(name+'.private.csv')).open('w',newline='',encoding='utf-8') as out:
        w=csv.DictWriter(out,fieldnames=fields);w.writeheader()
        w.writerows({k:json.dumps(v,ensure_ascii=False,default=str) if isinstance(v,(dict,list,tuple)) else v for k,v in r.items()} for r in records)
    text=['# Restricted actionable reconciliation report','', 'Read-only review. Recommendations are not executed corrections. Workstream remains OPEN.','']
    for r in records:
        text+=['## '+r['case']+' — '+r['decision'],'', 'Learner: '+str(r.get('learner_name') or '')+'; UUID: '+r['learner_uuid'],'',
            'Record identities: `'+json.dumps(r['record_identity'],default=str)+'`','',
            'Finding: '+r['finding'],'','Root cause / uncertainty: '+r['root_cause'],'',
            'Correct authority: '+r['correct_environment'],'','Recommended resolution: '+r['recommended_resolution'],'',
            'Evidence: '+json.dumps(r['evidence'],default=str),'']
    (folder/(name+'.private.md')).write_text('\n'.join(text),encoding='utf-8')


def main(folder):
    scope=read(folder/'scope.private.json');d=read(folder/'development-snapshot.private.json');p=read(folder/'production-snapshot.private.json')
    do={r['uuid']:r for r in read(folder/'development-owners.private.json')};po={r['uuid']:r for r in read(folder/'production-owners.private.json')}
    ps={r['id']:r for r in p['submissions']};ds={r['id']:r for r in d['submissions']}
    cases=[]
    for original in scope['cases']:
        r=dict(original);case=r['case'];source=ps[r['record_identity']['submission_id']]
        r['decision']='APPROVAL_REQUIRED';r['finding']=r['exact_discrepancy'];r['evidence']=[*r['supporting_evidence'],str(folder/'production-snapshot.private.json'),str(folder/'development-snapshot.private.json')]
        if case=='C005':
            r['finding']='Original pending 90-minute Extra Activity is absent. Source is unchanged; Dev has no corresponding Extra Activity or credit. December has protected signatures/signoffs.'
            r['root_cause']='Earlier restoration guard excluded the signed month. Current save code permits pending content with no progress pointer; the Dev Extra Activity table has no application trigger. This supports a content-only route, but does not establish approval to amend signed reporting history.'
            r['recommended_resolution']='Approve a signed-month supplement policy, then rehearse an additive pending-content-only restoration using the original UUID, timestamp, source snapshot and verified file references. Keep approved_minutes/progress_entry_id null. Assert original signatures, snapshots, actual hours and KSBs unchanged. Any later approval/credit requires its own protected-month decision.'
            r['evidence'] += [str(folder/'C005-content-only-feasibility.private.json'),'backend/learner_api/extra_activity_store.py:185','backend/learner_api/extra_activity_progress.py:196']
        elif case in ('C037','C051'):
            r['recommended_resolution']='Approve a versioned historical-duration representation with exact seconds and preserved original decimal aggregate/entries, and make serialization and approval readers understand it. Rehearse only the pending record with zero accepted credit. Do not round to integer minutes, clamp to 24 hours, or split into invented activities.'+(' Preserve the exact stored floating-point aggregate separately from the 196524-second entry sum; normalization requires an explicit decision.' if case=='C051' else ' Exact entry total is 26892 seconds.')
            r['evidence'] += ['backend/learner_api/extra_activity_store.py:61','backend/learner_api/extra_activity_progress.py:196']
        elif case.startswith('HQ'):
            target=ds[source['id']];require(source['status']=='draft' and not source['reviewed_at'] and not source['reviewed_by'],'Review status changed')
            require(source['quality_score']==target['quality_score'] and source['coach_feedback']==target['coach_feedback'],'Grade/feedback drift')
            r['finding']='Historical quality-check document is absent from Dev; this is a draft with no tutor reviewer or review timestamp. Numeric quality score and feedback match.'
            r['recommended_resolution']='Approve the canonical historical-check representation and reader contract. Import an immutable versioned source snapshot keyed by original submission ID and checkedAt/version, retaining its hash and file identities. Keep it labelled historical draft quality checking; do not mark the submission accepted, invent a tutor decision, replace current checks or recalculate the grade.'
            r['details']={**r.get('details',{}),'source_payload_sha256':hashlib.sha256(json.dumps(source['quality_check_result'],sort_keys=True).encode()).hexdigest(),'source_status':source['status'],'reviewer_present':False,'review_timestamp_present':False}
        elif case=='HOURS01':
            r['recommended_resolution']='Locate or obtain the historical planned-hours override decision. Evidence supports five rather than eight. If no approved eight-hour override exists, separately authorize/rehearse a correction of only expected_otjh on this exact progress row; preserve actual, claimed, verified time, grade, KSBs, source snapshot and current curriculum.'
        elif case=='QUIZ01':
            r['recommended_resolution']='Keep the quiz trashed and preserve its historic progress/grade/reference. Approve an explicit legacy-reference/archive mapping or documented intentional exclusion for the missing historical hierarchy. Do not restore it as active curriculum or attach an unrelated current component.'
        cases.append(r)
    ext=scope['external'][0];u=ext['after']['uuid'];owner=do[u]
    require(all(owner[k]==ext['after'][k] for k in ('programme_id','cohort_id','group_id')),'EXT-L001 changed')
    cases.append({'case':'EXT-L001','decision':'APPROVAL_REQUIRED','learner_uuid':u,'learner_name':owner['full_name'],
        'record_identity':{'development_learner_id':owner['id'],'production_learner_id':po[u]['id'],'before':ext['before'],'current_development':owner,'current_production':po[u]},
        'finding':'Recorded Dev programme/cohort/group divergence remains unchanged. Approval is explicitly unknown.',
        'root_cause':'External identity write outside this reconciliation; no documented curriculum approval has been established.',
        'correct_environment':'UNDETERMINED until an authorized curriculum decision. Production equality is not sufficient authority to revert Dev.',
        'recommended_resolution':'Obtain explicit approval or rejection of the exact three-field transition. Preserve current Dev state until that decision; review plan, standard and reporting-period impact before any later scoped change.',
        'evidence':[str(folder/'scope.private.json'),str(folder/'development-owners.private.json'),str(folder/'production-owners.private.json')]})
    for new in read(folder/'new-source-verification.private.json'):
        require(new['source_unchanged'] and new['children_unchanged'] and new['unrepresented_available'] and len(new['owned_plans'])==1 and not new['closed_scopes'],'New source eligibility changed')
        r={'case':new['case'],'decision':'VERIFIED_CORRECTION_RECOMMENDED','learner_uuid':new['learner_uuid'],'learner_name':new['learner_name'],
            'record_identity':{'source_progress_id':new['source']['id'],'development_plan_component_id':new['owned_plans'][0]['id']},
            'finding':'Unchanged Production native progress has no detected Dev counterpart; exactly one owned active plan and no protected proposed month/transfer.',
            'root_cause':'New live Production activity after the earlier restoration population.',
            'correct_environment':'Production for saved attempt, grade and timing facts; Dev for canonical owner/plan and assigned KSB definition.',
            'recommended_resolution':'After separate write authorization, use the established native restoration workflow with rollback rehearsal, fresh source/absence/protection guards and provenance. Preserve null actual_seconds and all saved timer/grade fields; restore children in the same transaction. Do not synthesize actual credit or a second reflection/Extra Activity.',
            'evidence':[str(folder/'new-source-verification.private.json')],'details':new}
        cases.append(r)
        for child in new['resolved_definitions']:
            require(child['assigned_standard_ksb_id'] is not None,'KSB definition unresolved')
            cases.append({**r,'case':new['case']+'-K'+str(child['position']),
                'record_identity':{'source_progress_id':new['source']['id'],'position':child['position'],'code':child['ksb_code'],'development_standard_ksb_id':child['assigned_standard_ksb_id']},
                'finding':'Exact source KSB child is absent with its parent and resolves uniquely within the learner-assigned standard.',
                'recommended_resolution':'Restore this child only with its verified parent, preserving position, weight, classification and the complete legacy snapshot; use the exact assigned standard definition and duplicate guards.', 'details':child})
    write_reports(folder,'CASE-DECISIONS',cases)
    groups=read(folder/'repeated-key-analysis.private.json');full={r['id']:r for r in d['full_progress']};journals={str(r['id']):r for r in read(folder/'development-journal-events.private.json')}
    unresolved={'RK053','RK055','RK063','RK070','RK078','RK202','RK217','RK241'};aliases={'RK123','RK168'}
    outcomes=[]
    for g in groups:
        rows=[full[i] for i in g['progress_ids']];j=[journals[r['source_activity_id'].split(':',1)[1]] for r in rows if r['source_system']=='journal']
        item={**g,'record_identity':{'development_progress_ids':g['progress_ids'],'canonical_activity_key':g['canonical_activity_key']},
            'evidence':[str(folder/'development-snapshot.private.json'),str(folder/'production-snapshot.private.json'),str(folder/'development-journal-events.private.json'),str(folder/'production-journal-events.private.json'),str(folder/'repeated-group-documents.private.json'),str(folder/'overall-group-projections.private.json')],
            'correct_environment':'Preserve Dev canonical relationships and both environments\' independent historical source records. A matching Production value is supporting evidence, not authority to overwrite history.',
            'overall_reader_status':'BLOCKED: current Overall identity policy withholds every row in this repeated-key group.',
            'duplicate_credit_verdict':'No exact duplicate award is independently established from the available event evidence.'}
        if g['case'] in unresolved:
            item.update(decision='APPROVAL_REQUIRED_EVENT_IDENTITY',finding='Both journal rows lack original source references in Production and Dev. Exact saved fields agree, but their event identities cannot be independently resolved.',
                root_cause='Pre-existing source-lineage gap in both environments; unique journal row IDs and a repeated activity label do not establish distinct attendance/work events.',
                correct_environment='UNDETERMINED for event identity and any excess duration. Both environments contain the same unresolved source history.',
                recommended_resolution='Obtain the original attendance register/work evidence and interval-level allocation decision for both IDs. If they are separate events, retain both. If the same event, approve a single authoritative allocation with non-destructive lineage and signed-month amendment controls. Preserve grades/KSBs; do not choose a row or subtract time by title, row age, equal durations or missing references.')
        elif g['case'] in aliases:
            item.update(decision='APPROVAL_REQUIRED_ALIAS_ALLOCATION',finding='An old-LMS historical-only source alias overlaps the journal\'s typed material/course route, while the credited rows retain different dates/periods and manual/source durations.',
                root_cause='Historical alias consolidation and later manual journal allocation expose the same material route. The alias is not another award, but the captured evidence does not conclusively establish whether the two credited events are separate study sessions.',
                correct_environment='Neither environment alone resolves the manual-versus-source event decision; preserve Dev lineage pending explicit allocation evidence.',
                recommended_resolution='Confirm whether the manual journal duration is additional/repeated study or replaces the imported event. Retain both historical rows. If it replaces credit, rehearse only a documented canonical allocation correction, preserving the original source and any signatures; if additional study, document the separate event/period so the reader can distinguish it.')
        else:
            if len(j)==len(rows) and all(x['source_ref'] for x in j) and len({x['source_ref'] for x in j})==len(j):
                reason='Distinct source-referenced journal activities, each with its own saved source record and allocation. Mixed assignment/evidence groups have zero or only one positive credit.'
            elif len(j)==len(rows):reason='A separately saved manual journal allocation is paired with a zero-credit history row; this group does not award its hours twice.'
            elif any(not r['source_system'] for r in rows):reason='Native attempts/drafts and retained import history. Distinct saved attempt instants and authored placements are preserved; ordinary retries are projected within each exact placement, while quiz reading retains its separate time. Unsubmitted drafts supply no timing award.'
            elif any(r['source_system']=='old_lms' for r in rows):reason='Separate typed source activities or course placements and historical periods. Matching numeric material IDs across different source courses are not the same event; source snapshots and historical-only aliases are not extra awards.'
            elif any(r['source_system']=='aptem' for r in rows):reason='Distinct source evidence records with zero projected OTJ and no duplicated mapped KSB credit in this group.'
            else:reason='Independent native-import and journal source records with separate event identities and saved periods; no exact shared event or document identity establishes duplicate credit.'
            item.update(decision='INTENTIONAL_HISTORY_NO_DATA_CORRECTION',finding=reason,
                root_cause='The canonical activity key is broader than the verified source/attempt/placement identity. Key collision is not sufficient evidence of a duplicate progress award.',
                recommended_resolution='Preserve all rows, source history, grades, hours and KSB mappings. Document the separate identities in the reader-resolution design; do not delete, merge or zero records to make keys unique. Approve and validate narrower Overall collision rules before accepting that report as complete.')
        item['journal_event_records']=j
        outcomes.append(item)
    require(len(outcomes)==321 and sum(len(r['rows']) for r in outcomes)==792,'Group coverage mismatch')
    write_reports(folder,'REPEATED-KEY-DECISIONS',outcomes)
    summary={'case_count':len(cases),'case_decisions':dict(Counter(r['decision'] for r in cases)),
        'groups':321,'progress_rows':792,'group_decisions':dict(Counter(r['decision'] for r in outcomes)),
        'verified_duplicate_awards':0,'duplicate_verdict_qualification':'No exact duplicate award established; ten event/allocation cases remain unresolved, not certified duplicate-free.',
        'stored_group_seconds':sum(r['stored_seconds'] for r in outcomes),'bounded_projected_group_seconds':sum(r['projected_seconds'] for r in outcomes),
        'overall_partial_groups':321,'overall_withheld_group_rows':792,
        'review_complete':True,'database_writes':False,'acceptance':'BLOCKED; workstream OPEN'}
    save(folder,'decision-summary.json',summary);print(json.dumps(summary),flush=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);main(ap.parse_args().folder)
