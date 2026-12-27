"""Read receipts only; write the full final ledger to the restricted evidence folder."""
import argparse
from collections import Counter, defaultdict
import csv
import json
import os
from pathlib import Path

from report_shared_assignment_parity import projection_difference


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def stable_rows(rows):
    return sorted(json.dumps(row, sort_keys=True) for row in rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('continuation', type=Path)
    parser.add_argument('baseline', type=Path)
    args = parser.parse_args()
    folder, continuation, baseline = (getattr(args, key).resolve()
                                      for key in ('folder', 'continuation', 'baseline'))
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if any(not path.is_relative_to(private) for path in (folder, continuation, baseline)):
        raise RuntimeError('Restricted evidence folders required')
    learners = {row['uuid']: row for row in read(folder / 'learners.private.json')}
    previous = {row['uuid']: row for row in read(baseline / 'per-learner-reconciliation.private.json')}
    initial = {env: read(continuation / (env + '-inventory.private.json'))
               for env in ('production', 'development')}
    final = {env: read(folder / (env + '-inventory.private.json')) for env in initial}
    source_stable = {key: stable_rows(initial['production'][key]) == stable_rows(final['production'][key])
                     for key in ('owners', 'submissions', 'progress', 'plan', 'catalogue')}
    if not all(source_stable.values()):
        raise RuntimeError('Production data changed; refresh the comparison')
    if stable_rows(initial['development']['owners']) != stable_rows(final['development']['owners']):
        raise RuntimeError('Canonical owner relationships changed')
    old_subs = {row['record']['id']: row for row in initial['development']['submissions']}
    new_subs = {row['record']['id']: row for row in final['development']['submissions']}
    guards = read(continuation / 'protected-repair-owners.private.json')
    protected = {repair['submission'] for owner in guards for repair in owner['repairs']}
    if len(protected) != 60 or any(old_subs[sid] != new_subs[sid] for sid in protected):
        raise RuntimeError('Prior sixty submission repairs are not preserved')
    projections, instant = {}, None
    for env in initial:
        projections[env] = {}
        label = '-corrected' if env == 'development' else ''
        for shard in range(4):
            data = read(folder / f'{env}{label}-{shard}-projection.private.json')
            instant = instant or data['as_of']
            if data['as_of'] != instant or set(projections[env]) & set(data['learners']):
                raise RuntimeError('Projection instants differ or shards overlap')
            projections[env].update(data['learners'])
        if set(projections[env]) != set(learners) or set(previous) != set(learners):
            raise RuntimeError('Incomplete shared population')
    approved = {row['uuid'] for row in read(baseline / 'approved-nondashboard-exceptions.private.json')
                ['verified_empty_assignment_profiles']}
    for data in projections.values():
        if {key for key, row in data.items() if row['status'] != 'projected'} != approved:
            raise RuntimeError('Approved exception population changed')
    if len(approved) != 25 or any(row['uuid'] in approved for snapshot in final.values()
                                for key in ('submissions', 'plan', 'progress') for row in snapshot[key]):
        raise RuntimeError('Approved exceptions are no longer empty')
    submissions = {row['id']: row for row in read(continuation / 'submission-cases.private.json')}
    count_cases = {row['uuid']: row for row in read(continuation / 'count-cases.private.json')}
    availability_cases = {row['uuid']: row for row in read(continuation / 'availability-cases.private.json')}
    old_attachment_cases = {(r['environment'], r['uuid'], r['submission'], r['filename']): r
                            for r in read(continuation / 'attachment-cases.private.json')}
    attachments = defaultdict(list)
    attachment_summary = {}
    for env in initial:
        refs = read(folder / (env + '-attachments.private.json'))['references']
        unresolved = []
        for ref in refs:
            item = dict(ref, environment=env)
            if ref['status'] != 'resolved':
                key = (env, ref['uuid'], ref['submission'], ref['filename'])
                if key not in old_attachment_cases:
                    raise RuntimeError('New attachment ambiguity requires investigation')
                item['cause'] = old_attachment_cases[key]['cause']
                unresolved.append(item)
            item['object_access'] = 'UNVERIFIED'
            attachments[ref['uuid']].append(item)
        attachment_summary[env] = {
            'references': dict(Counter(r['status'] for r in refs)),
            'unresolved_references': len(unresolved),
            'affected_learners': len({r['uuid'] for r in unresolved}),
            'root_causes': dict(Counter(r['cause'] for r in unresolved)),
        }
    quality = defaultdict(list)
    for row in read(baseline / 'quality-result-lineage.private.json')['source']:
        quality[row['uuid']].append(row['id'])
    receipts = [(path, read(path)) for path in continuation.glob('*commit.json')]
    for pointer in ('metadata-followup-folder.txt', 'missing-followup-folder.txt',
                    'later-accepted-folder.txt', 'historical-followup-folder.txt'):
        path = Path((continuation / pointer).read_text().strip()).resolve()
        if not path.is_relative_to(private):
            raise RuntimeError('Invalid receipt pointer')
        receipts.extend((file, read(file)) for file in path.glob('*commit.json'))
    if len(receipts) != 14 or any(r['status'] != 'PASS' or not r['committed'] for _, r in receipts):
        raise RuntimeError('Missing verified committed batch')
    totals, rows = Counter(), []
    def business_keys(records, uuid):
        return Counter((r['record'].get('learner_kind'), r['record'].get('activity_type'),
                        r['record'].get('activity_id'), r['record'].get('component_ref'))
                       for r in records if r['uuid'] == uuid)
    for uuid, learner in learners.items():
        source, target = (projections[env][uuid] for env in initial)
        delta = projection_difference(source, target)
        old, new = (business_keys(snapshot['development']['submissions'], uuid) for snapshot in (initial, final))
        if any(count > max(1, old[key]) for key, count in new.items()):
            raise RuntimeError('New multiple-submission activity key')
        reasons = []
        if uuid in approved:
            if learner['production_submissions'] or learner['development_submissions']:
                raise RuntimeError('Approved empty exception acquired submissions')
            totals['approved_exceptions'] += 1
        else:
            totals['counts_equal' if delta['counts_equal'] else 'counts_different'] += 1
            if not delta['counts_equal']:
                if not learner['differences'] or source['summary']['total'] != target['summary']['total']:
                    raise RuntimeError('Count difference needs a new root-cause investigation')
                reasons.append('completion_counts_blocked_by_unresolved_submission_evidence')
            totals['period_differences'] += not delta['period_equal']
            for key in ('production_only_components', 'development_only_components', 'schedule_differences'):
                totals[key] += len(delta[key])
            totals['duplicate_native_rows'] += delta['duplicate_native_rows']
            if not delta['period_equal']:
                reasons.append('canonical_programme_period_differs_from_legacy_source')
        differences = []
        for difference in learner['differences']:
            case = submissions[difference['id']]
            differences.append(dict(difference, cause=case['cause'], disposition='OPEN; source identity or learner work preservation blocks correction'))
        if differences:
            totals['learners_with_submission_differences'] += 1
            reasons.append('submission_records_differ')
        if quality[uuid]:
            reasons.append('legacy_quality_result_has_no_verified_normalized_mapping')
        if any(r['status'] != 'resolved' for r in attachments[uuid]):
            totals['attachment_identity_affected_learners'] += 1
            reasons.append('attachment_identity_unresolved')
        if attachments[uuid]:
            totals['attachment_object_access_unverified_learners'] += 1
        rows.append({'reference': learner['reference'], 'uuid': uuid,
            'production_owner': learner['production_owner'], 'development_owner': learner['development_owner'],
            'before': previous[uuid]['after'],
            'after': {'production': source.get('summary'), 'development': target.get('summary'),
                      'comparison': delta, 'submission_differences': differences},
            'original_count_case': count_cases.get(uuid),
            'original_availability_case': availability_cases.get(uuid),
            'original_count_case_status': ('OPEN' if not delta['counts_equal'] else 'RESOLVED') if uuid in count_cases else None,
            'availability_case_resolutions': [dict(component=case['component'], cause=case['cause'],
                status='RESOLVED' if case['component'] not in delta['production_only_components']
                    + delta['development_only_components'] + delta['schedule_differences'] else 'OPEN')
                for case in availability_cases.get(uuid, {}).get('cases', [])],
            'attachments': attachments[uuid], 'unmapped_quality_results': quality[uuid],
            'approved_exception': uuid in approved, 'unresolved': reasons,
            'authenticated_api_and_ui': 'NOT VERIFIED', 'ticket': 'OPEN'})
    if any(totals[key] for key in ('production_only_components','development_only_components','schedule_differences','duplicate_native_rows')):
        raise RuntimeError('Remaining assignment identity/schedule discrepancy needs investigation')
    original_submissions = [dict(case, final_status=('OPEN' if any(
        difference['id'] == case['id'] for row in rows for difference in row['after']['submission_differences']) else 'REPAIRED'))
        for case in submissions.values()]
    summary = {'ticket': 'OPEN', 'as_of': instant, 'shared_learners': len(rows), 'checks': dict(totals),
        'source_stability': source_stable, 'canonical_owners_preserved': True,
        'prior_submission_repairs_preserved': len(protected), 'introduced_duplicate_activity_keys': 0,
        'additional_submission_repairs': sum(r['final_status']=='REPAIRED' for r in original_submissions),
        'final_submission_inventory': read(folder / 'summary.json'), 'attachments': attachment_summary,
        'original_cases': {'counts': len(count_cases), 'availability': len(availability_cases),
                           'submission_records': len(submissions), 'submission_learners': len({r['uuid'] for r in submissions.values()})},
        'database_receipts': [{'path': str(path), **r} for path, r in receipts],
        'source_reference': 'origin/main reference code, not deployed-code attestation',
        'authenticated_api': 'BLOCKED', 'ui': 'BLOCKED', 'deployment': 'NOT PERFORMED'}
    for name, value in [('final-reconciliation-summary.json', summary),
                        ('final-per-learner.private.json', rows), ('final-original-submission-cases.private.json', original_submissions)]:
        (folder / name).write_text(json.dumps(value, indent=2), encoding='utf-8')
    with (folder / 'final-per-learner.private.csv').open('w', newline='', encoding='utf-8-sig') as output:
        writer = csv.writer(output)
        writer.writerow(['reference','source_counts','dev_counts','submission_differences','approved_exception','unresolved','acceptance'])
        for row in rows:
            writer.writerow([row['reference'], row['after']['production'], row['after']['development'],
                             len(row['after']['submission_differences']), row['approved_exception'],
                             '; '.join(row['unresolved']), 'OPEN; authenticated API/UI required'])
    print(json.dumps({key:summary[key] for key in ('ticket','shared_learners','checks','source_stability','additional_submission_repairs','attachments')}))


if __name__ == '__main__':
    main()
