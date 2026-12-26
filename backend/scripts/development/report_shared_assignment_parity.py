"""Build a private, fail-closed before/after report from completed audit receipts."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
import os
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def index(snapshot, key):
    result = defaultdict(list)
    for row in snapshot[key]:
        result[row['uuid']].append(row.get('record', row))
    return result


def availability(projection):
    rows = projection.get('native', [])
    return {str(row['id']): {key: row.get(key) for key in
            ('module_id', 'date', 'date_source', 'date_needs_review', 'week_start', 'week_end')}
            for row in rows}


def projection_difference(source, target):
    a, b = availability(source), availability(target)
    return {'counts_equal': source.get('summary') == target.get('summary'),
            'period_equal': source.get('period') == target.get('period'),
            'production_only_components': sorted(a.keys() - b.keys()),
            'development_only_components': sorted(b.keys() - a.keys()),
            'schedule_differences': [key for key in sorted(a.keys() & b.keys()) if a[key] != b[key]],
            'duplicate_native_rows': len(target.get('native', [])) - len(b)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--review-folder', required=True, type=Path)
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    if not args.review_folder.resolve().is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted review evidence folder required')
    before = {r['uuid']: r for r in read(folder / 'learners.private.json')}
    after = {r['uuid']: r for r in read(folder / 'after/learners.private.json')}
    if set(before) != set(after):
        raise RuntimeError('Shared population changed; rebase the comparison explicitly')
    prod = read(folder / 'production-projection.private.json')
    dev_before = read(folder / 'development-projection.private.json')
    shards = [read(folder / f'development-after-{i}-projection.private.json') for i in range(4)]
    dev_after = {}
    for shard in shards:
        if shard['as_of'] != prod['as_of'] or set(dev_after) & set(shard['learners']):
            raise RuntimeError('Overlapping shards or different comparison instants')
        dev_after.update(shard['learners'])
    if set(dev_after) != set(after) or set(prod['learners']) != set(after):
        raise RuntimeError('Full-population service replay is incomplete')
    baseline_p = read(folder / 'production-inventory.private.json')
    final_p = read(folder / 'after/production-inventory.private.json')
    baseline_d = read(folder / 'development-inventory.private.json')
    final_d = read(folder / 'after/development-inventory.private.json')
    stable_source = all(baseline_p[k] == final_p[k] for k in ('owners', 'submissions', 'progress', 'catalogue'))
    if not stable_source:
        raise RuntimeError('Production source changed; refresh the service reference')
    plans = [index(s, 'plan') for s in (final_p, final_d)]
    catalogue_d = {r['record']['id'] for r in final_d['catalogue']}
    progress = [index(s, 'progress') for s in (final_p, final_d)]
    submissions = [index(s, 'submissions') for s in (baseline_d, final_d)]
    attachments = [index(read(folder / f'after/{env}-attachments.private.json'), 'references')
                   for env in ('production', 'development')]
    approved = {r['uuid'] for r in read(folder / 'approved-nondashboard-exceptions.private.json')['verified_empty_assignment_profiles']}
    quality = defaultdict(list)
    for row in read(folder / 'quality-result-lineage.private.json')['source']:
        quality[row['uuid']].append(row['id'])
    lineage = defaultdict(list)
    for row in read(folder / 'availability-classification.private.json'):
        lineage[row['uuid']].append(row)
    updates = Path((folder / 'updates-folder.txt').read_text().strip())
    moved = Path((updates / 'moved-week-folder.txt').read_text().strip())
    held = {r['id']: r.get('reason') for path in (folder, updates) for r in read(path / 'repair-held.private.json')}
    receipts = [read(path / 'commit.json') for path in (folder, updates, moved)]
    if any(r['status'] != 'PASS' or not r['committed'] for r in receipts):
        raise RuntimeError('Missing successful database receipt')
    changes = defaultdict(list)
    review_receipt = read(args.review_folder / 'committed.json')
    if not review_receipt.get('committed') or not review_receipt.get('verified'):
        raise RuntimeError('Review correction receipt is not verified')
    for row in read(args.review_folder / 'preimages.private.json')['after'].values():
        changes[row['uuid']].append({'operation': 'verified_review_fields_only', 'submission': row['id']})
    for path in (folder, updates, moved):
        manifest = read(path / 'repair-manifest.private.json')
        # The manifest is a list, with each row's canonical owner recorded.
        for row in manifest:
            changes[row['owner']['uuid']].append({'operation': row['operation'], 'submission': row['submission']['id']})
    rows = []
    totals = Counter()
    for uuid, current in after.items():
        source, old, new = prod['learners'][uuid], dev_before['learners'][uuid], dev_after[uuid]
        delta = projection_difference(source, new)
        reasons = []
        exception = uuid in approved
        if exception:
            if current['production_submissions'] or current['development_submissions'] or any(x[uuid] for x in plans + progress):
                raise RuntimeError('Approved non-dashboard exception no longer has empty assignment records')
            totals['approved_nondashboard_exceptions'] += 1
        elif source['status'] != 'projected' or new['status'] != 'projected':
            reasons.append('service_projection_blocked_or_warned')
        else:
            totals['service_counts_match' if delta['counts_equal'] else 'service_counts_differ'] += 1
            if not delta['counts_equal']:
                reasons.append('dashboard_assignment_counts_differ')
            if not delta['period_equal']:
                reasons.append('reporting_period_differs')
            if any(delta[k] for k in ('production_only_components', 'development_only_components', 'schedule_differences')):
                reasons.append('assignment_availability_or_schedule_differs')
            if delta['duplicate_native_rows']:
                reasons.append('duplicate_native_assignment_rows')
        for difference in current['differences']:
            difference['reason'] = held.get(difference['id'], 'Dev-only record preserved' if difference['category'] == 'dev_only' else 'Unresolved content or attempt conflict')
        if current['differences']:
            reasons.append('submission_records_differ')
        if quality[uuid]:
            reasons.append('production_quality_review_result_has_no_verified_dev_mapping')
        attachment_states = [dict(Counter(r['status'] for r in a[uuid])) for a in attachments]
        if any(any(status != 'resolved' for status in statuses) for statuses in attachment_states):
            reasons.append('attachment_metadata_missing_or_ambiguous')
        if any(a[uuid] for a in attachments):
            reasons.append('attachment_object_access_unverified')
        owned = {r['component_id'] for r in plans[1][uuid]}
        unavailable = [{'component': component, 'classification':
                        'absent_from_dev_catalogue' if component not in catalogue_d else
                        'absent_from_canonical_owned_plan' if component not in owned else
                        'owned_component_filtered_by_visibility_or_current_module'}
                       for component in delta['production_only_components']]
        def multiple_activity_rows(values):
            c = Counter((r.get('learner_kind'), r.get('activity_type'), r.get('activity_id'), r.get('component_ref')) for r in values)
            return {str(k): v for k, v in c.items() if v > 1}
        before_multiple, after_multiple = (multiple_activity_rows(s[uuid]) for s in submissions)
        introduced_multiple = {k: v for k, v in after_multiple.items() if v > before_multiple.get(k, 1)}
        if introduced_multiple:
            reasons.append('new_multiple_submission_activity_rows_require_review')
        for reason in set(reasons):
            totals[reason] += 1
        record = {'reference': current['reference'], 'uuid': uuid,
            'production_owner': current['production_owner'], 'development_owner': current['development_owner'],
            'before': {'production_dashboard': source.get('summary'), 'development_dashboard': old.get('summary'),
                       'submission_differences': before[uuid]['differences'],
                       'production_submissions': before[uuid]['production_submissions'],
                       'development_submissions': before[uuid]['development_submissions']},
            'after': {'production_dashboard': source.get('summary'), 'development_dashboard': new.get('summary'),
                      'production_submissions': current['production_submissions'],
                      'development_submissions': current['development_submissions'],
                      'submission_differences': current['differences'], 'projection_comparison': delta,
                      'unavailable_assignment_classification': unavailable,
                      'verified_unavailability_lineage': lineage[uuid],
                      'production_attachment_states': attachment_states[0], 'development_attachment_states': attachment_states[1],
                      'quality_review_result_unmapped_submissions': quality[uuid],
                      'introduced_multiple_submission_activity_rows': introduced_multiple},
            'database_repairs': changes[uuid], 'approved_nondashboard_exception': exception,
            'unresolved': sorted(set(reasons)),
            'authenticated_api': 'NOT VERIFIED', 'learner_dashboard': 'NOT VERIFIED',
            'acceptance': 'APPROVED NON-DASHBOARD EXCEPTION; EMPTY RECORDS VERIFIED' if exception else 'OPEN; API/UI verification required' }
        rows.append(record)
    summary = {'shared_learners': len(rows), 'before': read(folder / 'summary.json'),
        'after': read(folder / 'after/summary.json'), 'checks': dict(totals),
        'production_reference_unchanged': stable_source,
        'dev_owned_plans_unchanged': {r['plan_component_id']: r for r in baseline_d['plan']} == {r['plan_component_id']: r for r in final_d['plan']},
        'dev_owner_relationships_unchanged': baseline_d['owners'] == final_d['owners'],
        'dev_assignment_catalogue_unchanged': baseline_d['catalogue'] == final_d['catalogue'],
        'database_commit_receipts': receipts, 'review_commit_receipt': review_receipt, 'as_of': prod['as_of'],
        'qualification': 'Production data read-only; service replay uses origin/main reference code, not deployed-code attestation. Service slice excludes attendance and later Home stages. Not authenticated API/UI verification.',
        'ticket_status': 'OPEN'}
    (folder / 'reconciliation-summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    (folder / 'per-learner-reconciliation.private.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
    (folder / 'unresolved-cases.private.json').write_text(json.dumps(
        [row for row in rows if row['unresolved']], indent=2), encoding='utf-8')
    with (folder / 'per-learner-reconciliation.private.csv').open('w', newline='', encoding='utf-8-sig') as file:
        writer = csv.writer(file)
        writer.writerow(['reference', 'production_enrolment', 'development_enrolment', 'production_completed/total',
            'dev_before_completed/total', 'dev_after_completed/total', 'submission_differences_before',
            'submission_differences_after', 'approved_exception', 'unresolved', 'acceptance'])
        def display(value):
            return f"{value['completed']}/{value['total']}" if value else 'unavailable'
        for row in rows:
            writer.writerow([row['reference'], row['production_owner']['enrolment_id'], row['development_owner']['enrolment_id'],
                display(row['before']['production_dashboard']), display(row['before']['development_dashboard']),
                display(row['after']['development_dashboard']), len(row['before']['submission_differences']),
                len(row['after']['submission_differences']), row['approved_nondashboard_exception'],
                '; '.join(row['unresolved']), row['acceptance']])
    print(json.dumps({'shared_learners': len(rows), 'checks': dict(totals), 'ticket_status': 'OPEN'}))


if __name__ == '__main__':
    main()
