"""Build private case-by-case findings from read-only follow-up evidence."""
import argparse
import csv
import json
from decimal import Decimal
from pathlib import Path
from collections import Counter
from final_reconciliation_guard import read, save, require


def main():
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);args=ap.parse_args();f=args.folder
    scope=read(f/'scope.private.json');p=read(f/'production-targeted.private.json');d=read(f/'development-targeted.private.json')
    ps={x['id']:x for x in p['submissions']};ds={x['id']:x for x in d['submissions']}
    po={x['uuid']:x for x in p['owners']};do={x['uuid']:x for x in d['owners']}
    supp=read(f/'development-lineage-supplement.private.json');findings=[]
    def add(case,uuid,category,identity,discrepancy,cause,correct,resolution,status,evidence,details=None):
        owner=po[uuid];target=do[uuid]
        findings.append(dict(case=case,learner_name=owner.get('full_name') or target.get('full_name'),learner_uuid=uuid,
            production_learner_id=owner['id'],development_learner_id=target['id'],production_enrolment_id=owner.get('enrolment_id'),
            development_enrolment_id=target.get('enrolment_id'),category=category,record_identity=identity,
            exact_discrepancy=discrepancy,root_cause=cause,correct_environment=correct,recommended_resolution=resolution,
            status=status,supporting_evidence=[str(f/x) if not x.startswith('backend/') else x for x in evidence],details=details or {}))
    session=read(f/'session-authority.private.json');durations={x['case']:x for x in read(f/'duration-authority.private.json')}
    for c in scope['held']:
        sid=c['submission_id'];src=ps[sid];uuid=c['learner_uuid'];ident={'submission_id':sid,'activity_id':src['activity_id'],'component_ref':src.get('component_ref')}
        common={'source_status':src['status'],'source_hours':src['actual_time_hours'],'saved_grade':src.get('quality_score'),'source_submitted_at':src['submitted_at'],'attachment_identity_checks':c['attachment_identity_checks']}
        if c['case'] in ('C001','C054'):
            proof=next(x for x in session['development'] if x['case']==c['case']);oid=proof['component']['settings_json']['teamsOccurrenceId'];oc=[x for x in proof['occurrences'] if x['id']==oid];att=[x for x in proof['attendance'] if x['occurrence_id']==oid]
            require(len(proof['owner_module'])==1 and len(oc)==1,'Session identity ambiguous')
            common.update(owned_module=proof['owner_module'],occurrence=oc,existing_attendance=att)
            add(c['case'],uuid,'held restoration',ident,'Pending source session reflection is absent on Dev; no component-level plan/progress pointer exists.',
                'The previous repair guard required an owned component row or native progress. Fresh evidence proves active module ownership and exact authored occurrence instead; this was a restoration guard limitation, not proof that the learner lacked the session.',
                'Production for saved reflection content/status; Dev for canonical module/occurrence ownership.',
                'Recommend guarded restoration of the original pending submission only, preserving historical identifiers and null plan/progress pointers where no genuine row exists. Do not create a plan component, attendance event, accepted progress, KSB credit or additional hours. Preserve the existing attendance rows.',
                'SUPPORTED_RESTORATION_NOT_APPLIED',['session-authority.private.json','production-targeted.private.json','backend/learner_api/reflection_submissions.py'],common)
        elif c['case']=='C022':
            links=[x for x in supp['quiz_links'] if x['quiz_id']==5979];plans=[x for x in supp['plan_components'] if x['owner_id']==do[uuid]['id'] and x['curriculum_component_id'] in {z['component_id'] for z in links}]
            require(len(plans)==1 and not plans[0].get('retired_at'),'Draft quiz owned link ambiguous')
            common.update(quiz_id=5979,quiz_links=links,unique_owned_plan=plans[0],current_quiz_status=next(x['status'] for x in supp['quizzes'] if x['id']==5979))
            add(c['case'],uuid,'held restoration',ident,'Original quiz draft is absent; source has no component/progress pointer.',
                'The repair guard checked direct component/progress lineage and missed the quiz-to-component link. Two Dev quiz links exist, but only one belongs to this learner through an active plan component.',
                'Production for draft history; Dev for the unique owned quiz relationship.',
                'Recommend restoring the exact original draft with documented quiz-to-owned-plan lineage. Preserve null historical component/progress fields unless an explicit canonical field is required. Keep the quiz draft; do not publish it, fabricate an attempt, or award hours/KSB credit.',
                'SUPPORTED_RESTORATION_NOT_APPLIED',['development-lineage-supplement.private.json','production-targeted.private.json'],common)
        elif c['case']=='C005':
            common.update(protection=read(f/'protected-month-authority.private.json'))
            add(c['case'],uuid,'held restoration',ident,'Pending 1.5-hour Extra Activity is missing; the December month has two signatures and two signoffs.',
                'The source submission was saved on 24 December after signatures dated 11 December. An open target container does not remove the signed historical snapshot protection.',
                'Production owns the later pending content; Dev is correct to preserve the signed month. Neither permits silent rewriting of the signed snapshot.',
                'Use an explicitly approved signed-month amendment/supplement workflow that retains original signatures, hashes and prior totals. Restore pending content only after that workflow is agreed; no approval, progress credit or implicit unlock.',
                'BLOCKED_SIGNED_MONTH',['protected-month-authority.private.json'],common)
        else:
            proof=durations[c['case']];common.update(duration_evidence=proof)
            cause='Native Extra Activities require integral minutes; saved source time entries contain genuine fractional minutes.'
            if c['case']=='C051':cause+=' The aggregate also exceeds 24 hours. Saved individual entries sum to 54.59 hours, whereas the aggregate is 54.589999999999996; floating-point serialization is a plausible explanation, but its exact producing calculation was not recovered.'
            add(c['case'],uuid,'held restoration',ident,f"Source aggregate {src['actual_time_hours']} hours; exact saved-entry sum {proof['exact_item_sum_hours']} hours / {proof['exact_item_sum_seconds']} seconds cannot fit native integer minutes.",cause,
                'Production preserves the original declaration and time-entry detail; Dev minute-only storage cannot losslessly represent it.',
                'Approve a precise historical-duration representation (for example exact seconds with an explicit historical import rule), and validate API serialization/hour calculations before restoration. Retain original aggregate and individual entries; do not round, clamp, split into invented submissions or award pending credit. For C051, explicitly approve any normalization to the evidenced 54.59-hour entry sum.',
                'BLOCKED_DURATION_REPRESENTATION',['duration-authority.private.json','backend/learner_api/extra_activity_store.py'],common)
    kproof={x['case']:x for x in read(f/'ksb-authority.private.json')}
    for c in scope['ksbs']:
        proof=kproof[c['case']];uuid=c['learner_uuid'];ident={'submission_id':c['submission'],'production_progress_id':c['production_progress'],'development_progress_id':c['development_progress']}
        if proof['development_codes']:
            require(proof['development_standard_pointers_match_assignment'] and proof['development_codes']==proof['component_codes']==proof['production_component_codes'],'Curriculum mapping mismatch')
            add(c['case'],uuid,'KSB mapping decision',ident,f"Production progress has no KSB rows; Dev has {len(proof['development_codes'])}: {', '.join(proof['development_codes'])}. Saved learner selections: {', '.join(c['source_submission_selected_codes'])}.",
                'The comparison mixed curriculum-derived progress evidence with learner-selected reflection codes. Dev exactly matches both environments’ component code sets and the learner’s assigned standard IDs. This establishes architectural consistency; the original individual mapping-insert actor/receipt was not recovered.',
                'Preserve Dev canonical curriculum mappings; the saved learner selection is a separate historical fact, not an instruction to delete other component mappings.',
                'No corrective write recommended. Retain all standard identities, weights and reflection selections. Do not force progress mappings to the smaller saved selection or the empty Production progress set.',
                'EXPLAINED_PRESERVE_DEV',['ksb-authority.private.json','backend/learner_api/ksb_definition_links.py'],proof)
        else:
            require(proof['native_restore_source_matches'] and proof['progress_identity_fields_match'] and proof['production_codes']==proof['component_codes']==proof['production_component_codes'],'Historical mapping evidence incomplete')
            require(all(x in proof['assigned_definitions'] for x in proof['production_codes']),'Assigned definition unresolved')
            add(c['case'],uuid,'KSB mapping decision',ident,f"Dev native restored progress has no KSB children; source has {', '.join(proof['production_codes'])}. Saved reflection selections differ from this curriculum mapping set.",
                'The exact native parent was restored with a source_progress_id receipt, but its historical KSB children are absent. Both current component mapping sets independently agree with the source children; the earlier selection mismatch was not sufficient to reject those curriculum-derived links.',
                'Production for exact historical child rows; Dev for parent identity and uniquely assigned standard definitions.',
                'Recommend inserting only the evidenced missing children, preserving source positions/code/weight/classification and original snapshot, resolved through the current assigned standard. Do not add a progress row, alter hours, rewrite learner selections or remove other KSBs. Rehearse and recheck exclusions/protected history before any later authorized write.',
                'SUPPORTED_KSB_RESTORATION_NOT_APPLIED',['ksb-authority.private.json','backend/learner_api/ksb_definition_links.py'],proof)
    for q in read(f/'quality-authority.private.json'):
        add(q['case'],q['learner_uuid'],'historical review evidence',{'submission_id':q['submission']},
            'The complete Production quality_check_result/chapterReview payload has no identical Dev submission subtree or corresponding schema column; numeric grade and feedback match.',
            'The legacy schema stores versioned review checks, file/snapshot evidence and review provenance separately from quality_score. Dev lacks that field and a verified equivalent reader. The exact historical drop/import operation was not located; absence must not be described as an approved discard.',
            'Production for the historical review payload; Dev for its canonical record structure. Neither quality_score nor qualityChecks substitutes for the whole payload.',
            'Design an immutable, versioned canonical review-evidence import and reader mapping. Preserve the full original payload, hash, review timestamps and referenced file identities; retain token-like values privately. Validate authenticated staff/learner access before acceptance. Do not overwrite current grades or feedback.',
            'BLOCKED_REVIEW_EVIDENCE_MAPPING',['quality-authority.private.json','production-targeted.private.json','development-targeted.private.json'],q)
    for h in scope['hours']:
        add('HOURS01',h['learner_uuid'],'historical planned hours',{'submission_id':h['submission'],'production_progress_id':h['production_progress']['id'],'development_progress_id':h['development_progress']['id']},
            'Production saved submission/progress specify five planned hours; Dev progress specifies eight. Current Dev component also specifies five, with its last component update predating the submission.',
            'A progress-level planned value diverges from the historical submission and current catalogue. No module_hours_audit row or verified approval/repair receipt explaining eight was found; the exact writer is unresolved. Dev progress creation/update is dated 23 November.',
            'Evidence favors the Production historical value of five; an approved historical eight-hour override remains unverified.',
            'Seek the historical override decision. If none exists, recommend changing only this progress expected_otjh from eight to five after authorization/rehearsal; preserve curriculum, actual/claimed/verified time, grades and all KSBs. Do not alter current module hours.',
            'BLOCKED_HISTORICAL_OVERRIDE_DECISION',['production-targeted.private.json','development-targeted.private.json','planned-hour-history-search.private.json','planned-hour-historical-rows.private.json'],h)
    for c in scope['quiz']:
        src=ps[c['submission_id']];dst=ds[c['submission_id']];uuid=next(x['uuid'] for x in p['owners'] if str(x['enrolment_id'])==str(src['learner_id']))
        add('QUIZ01',uuid,'historical component lineage',{'submission_id':src['id'],'quiz_id':2661,'legacy_component_id':dst['component_ref'],'progress_id':dst['progress_entry_id']},
            'Dev submission/native progress retain a legacy component ID absent from Dev catalogue; Production submission has null component_ref. Production retains the old component, week and module. Quiz 2661 is trash in both environments; its component link remains only in Production.',
            'Historical progress identity survived while the corresponding catalogue hierarchy/link did not migrate to Dev. No matching archive deletion/approval receipt was found, so the missing hierarchy is not automatically classified as approved curriculum removal.',
            'Preserve Dev historical progress/submission identity. Production supplies evidence of the old component hierarchy, not automatic authority to republish a trashed quiz or restore curriculum.',
            'Record an explicit legacy-reference mapping/archive decision. Keep the historical reference and grades; do not clear it or reconnect it to an unrelated current component. Confirm the approved curriculum treatment before any catalogue restoration.',
            'BLOCKED_LEGACY_CATALOGUE_DECISION',['production-legacy-quiz.private.json','development-legacy-quiz.private.json','production-legacy-quiz-parent.private.json','development-legacy-quiz-parent.private.json'],{'source_component_ref':src['component_ref'],'development_component_ref':dst['component_ref']})
    authorities={x['case']:x for x in read(f/'new-progress-authority.private.json')};alternates={x['case']:x for x in read(f/'new-progress-alternate-lineage.private.json')}
    for n in read(f/'new-progress-lineage.private.json'):
        a=authorities[n['case']];alt=alternates[n['case']];src=n['source'];uuid=n['learner_uuid']
        require(a['has_unique_owned_plan'] and not alt['all_kind_exact_activity_or_native_lineage_candidates'],'New native lineage ambiguous')
        detail={'source':src,'canonical_authority':a,'alternate_lineage':alt}
        resolution='Recommend exact native progress restoration with source ID provenance, the verified canonical learner/plan relationship, original attempt timing/grade/completion fields and null actual_seconds preserved. Recheck absence immediately before any later authorized transaction. Do not copy claimed seconds into actual_seconds or add a second reflection/Extra Activity allocation.'
        if src['kind']=='quiz_reading':resolution+=' This row has no saved duration, submission timestamp or grade; preserve those nulls and do not infer reading credit from the paired quiz.'
        add(n['case'],uuid,'new Production progress',{'production_progress_id':src['id'],'component_ref':src.get('component_ref'),'quiz_ref':src.get('quiz_ref')},
            f"New source {src['kind']} progress created {src['ssot_created_at']} is absent on Dev; no exact activity/native-lineage counterpart was found across any progress kind for this learner.",
            'Source activity was created after the original 09:58 reconciliation baseline. Its unchanged source row and distinct kind/timestamps establish new native history rather than a previously repaired submission being lost.',
            'Production for the original native attempt/completion; Dev for canonical learner and the unique owned plan relationship.',resolution,
            'SUPPORTED_PROGRESS_RESTORATION_NOT_APPLIED',['new-progress-lineage.private.json','new-progress-alternate-lineage.private.json','new-progress-authority.private.json'],detail)
        for k in n['ksbs']:
            code=k['ksb_code'];definition=a['assigned_definitions'].get(code);require(definition is not None,'New child assigned definition unresolved')
            add(n['case']+'-K'+str(k['position']),uuid,'new Production KSB child',{'production_progress_id':src['id'],'position':k['position'],'ksb_code':code,'development_assigned_standard_id':definition},
                f"Historical child {code}, position {k['position']}, weight {k['weight']} is absent with its new parent.",
                'The parent was created after the baseline; its five total children have no Dev parent on which to exist. Each code resolves uniquely in the learner’s assigned standard.',
                'Production for child snapshot/weight; Dev for assigned standard identity and restored parent.',
                'Recommend restoring this exact child in the same future transaction as its verified parent. Preserve the full legacy snapshot; guard unique parent/code/standard identity and do not grant separate duplicate KSB credit.',
                'SUPPORTED_KSB_CHILD_RESTORATION_NOT_APPLIED',['new-progress-authority.private.json','new-progress-lineage.private.json'],{'source_child':k,'standard_definition_id':definition})
    require(len(findings)==40,'Expected 40 individually reported records/decisions')
    save(f,'CASE-REPORT.private.json',findings)
    with (f/'CASE-REPORT.private.csv').open('w',newline='',encoding='utf-8') as out:
        writer=csv.DictWriter(out,fieldnames=list(findings[0]));writer.writeheader();writer.writerows({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v for k,v in row.items()} for row in findings)
    text=['# Remaining reconciliation — private learner-level investigation','','Read-only investigation. No changes applied. EXT-L001 remains unchanged and BLOCKED pending explicit approval. Workstream OPEN.','',
        'Each identity below is from exact source/UUID/canonical lineage. Recommendations are not authorization to write. Original snapshots include sensitive review metadata and must remain private.','']
    for x in findings:
        text.extend([f"## {x['case']} — {x['learner_name']}",'',f"Learner UUID: `{x['learner_uuid']}`. Production profile: `{x['production_learner_id']}`; Dev profile: `{x['development_learner_id']}`. Category: {x['category']}.",'',
          'Exact record: `'+json.dumps(x['record_identity'],ensure_ascii=False)+'`','',f"**Discrepancy:** {x['exact_discrepancy']}",'',f"**Root cause / certainty:** {x['root_cause']}",'',f"**Correct environment:** {x['correct_environment']}",'',f"**Recommended resolution:** {x['recommended_resolution']}",'',f"**Status:** {x['status']}",'','Evidence: '+ '; '.join('`'+z+'`' for z in x['supporting_evidence'])+'.',''])
    (f/'CASE-REPORT.private.md').write_text('\n'.join(text),encoding='utf-8')
    summary={'records':len(findings),'affected_learners':len({x['learner_uuid'] for x in findings}),'statuses':dict(Counter(x['status'] for x in findings)),
             'database_writes':False,'deployments':False,'EXT-L001':'Unchanged; approval unknown; BLOCKED','workstream':'OPEN'}
    save(f,'summary.json',summary);print(json.dumps({'folder':str(f),**summary}))


if __name__=='__main__':main()
