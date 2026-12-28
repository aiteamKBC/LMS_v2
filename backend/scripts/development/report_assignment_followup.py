"""Verify the three repaired graphs and full read-only service replay receipts."""
import argparse
from collections import Counter
import csv
import json
import os
from pathlib import Path

from report_shared_assignment_parity import projection_difference


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('previous',type=Path)
    args=parser.parse_args()
    folder,previous=args.folder.resolve(),args.previous.resolve()
    private=(Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()
    if not all(path.is_relative_to(private) for path in (folder,previous)):
        raise RuntimeError('Restricted evidence folders required')
    rehearsal,commit=(read(folder/name) for name in ('rehearsal.json','commit.json'))
    if not (rehearsal['status']==commit['status']=='PASS' and rehearsal['rollback_verified']
            and commit['committed'] and rehearsal['manifest_digest']==commit['manifest_digest']):
        raise RuntimeError('Exact successful rehearsal and committed verification required')
    manifest=read(folder/'repair-manifest.private.json')
    scoped=read(folder/'baseline-case-references.private.json')
    expected_owners={r['uuid']:r['development_owner']['enrolment_id'] for r in scoped}
    if len(manifest)!=3 or len(expected_owners)!=3 or {
            r['source']['uuid']:r['owner']['enrolment_id'] for r in manifest}!=expected_owners:
        raise RuntimeError('Follow-up scope differs')
    changed={r['submission']['id'] for r in manifest}
    old_inventory=read(previous/'development-inventory.private.json')
    new_inventory=read(folder/'development-inventory.private.json')
    stable=lambda rows:sorted(json.dumps(row,sort_keys=True) for row in rows)
    old={row['record']['id']:row for row in old_inventory['submissions']}
    new={row['record']['id']:row for row in new_inventory['submissions']}
    if {key:value for key,value in old.items() if key not in changed}!={key:value for key,value in new.items() if key not in changed}:
        raise RuntimeError('Unrelated submission data changed since the previous full audit')
    for key in ('owners','plan','catalogue'):
        if stable(old_inventory[key])!=stable(new_inventory[key]):
            raise RuntimeError('Canonical ownership, assignment plan or catalogue drift')
    guards=sum((read(folder/name) for name in
                ('protected-repair-owners.private.json','additional-protected-repairs.private.json')),[])
    protected={repair['submission'] for owner in guards for repair in owner['repairs']}
    if len(protected)!=76 or any(old[sid]!=new[sid] for sid in protected):
        raise RuntimeError('Previously repaired submissions changed')
    learners={row['uuid']:row for row in read(folder/'learners.private.json')}
    baseline=read(previous/'final-per-learner.private.json')
    approved={row['uuid'] for row in baseline if row['approved_exception']}
    for inventory in (new_inventory,read(folder/'production-inventory.private.json')):
        if any(row['uuid'] in approved for key in ('submissions','plan','progress') for row in inventory[key]):
            raise RuntimeError('An approved empty exception now has assignment data')
    source,target={},{}
    instant=None
    for env,values in [('production',source),('development',target)]:
        for shard in range(4):
            data=read(folder/f'{env}-{shard}-projection.private.json')
            instant=instant or data['as_of']
            if instant!=data['as_of'] or set(values)&set(data['learners']):
                raise RuntimeError('Overlapping projections or differing instants')
            values.update(data['learners'])
        if set(values)!=set(learners) or len(values)!=538:
            raise RuntimeError('Full population is not covered')
        if {key for key,value in values.items() if value['status']!='projected'}!=approved or len(approved)!=25:
            raise RuntimeError('Approved exception population changed')
    results=[]
    for uuid,learner in learners.items():
        delta=projection_difference(source[uuid],target[uuid])
        if uuid not in approved and (not delta['counts_equal'] or any(delta[key] for key in
            ('production_only_components','development_only_components','schedule_differences','duplicate_native_rows'))):
            raise RuntimeError('Remaining count, availability or schedule discrepancy')
        if uuid in expected_owners and learner['differences']:
            raise RuntimeError('Requested learner still has submission differences')
        results.append({'reference':learner['reference'],'uuid':uuid,'development_owner':learner['development_owner'],
            'production':source[uuid].get('summary'),'development':target[uuid].get('summary'),
            'comparison':delta,'submission_differences':learner['differences'],
            'approved_exception':uuid in approved,'authenticated_api_ui':'NOT VERIFIED'})
    attachment_counts={}
    for env in ('production','development'):
        refs=read(folder/f'{env}-attachments.private.json')['references']
        attachment_counts[env]=dict(Counter(row['status'] for row in refs))
    summary={'status':'ASSIGNMENT_COUNTS_AND_AVAILABILITY_VERIFIED; TICKET OPEN','shared_learners':538,
        'matching_completed_total_counts':513,'approved_exceptions':25,
        'availability_and_schedule_differences':0,'prior_submission_repairs_preserved':76,
        'all_other_submissions_unchanged':True,'owners_plan_catalogue_unchanged':True,
        'as_of':instant,'database_commit':commit,'inventory':read(folder/'summary.json'),
        'attachment_metadata_states':attachment_counts,'attachment_object_access':'NOT VERIFIED',
        'authenticated_api_ui':'NOT VERIFIED','deployment':'NOT PERFORMED'}
    (folder/'followup-summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    (folder/'followup-per-learner.private.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
    with (folder/'followup-per-learner.private.csv').open('w',newline='',encoding='utf-8-sig') as output:
        writer=csv.writer(output)
        writer.writerow(['reference','source','development','submission_differences','approved_exception'])
        for row in results:writer.writerow([row['reference'],row['production'],row['development'],len(row['submission_differences']),row['approved_exception']])
    print(json.dumps(summary))


if __name__=='__main__':
    main()
