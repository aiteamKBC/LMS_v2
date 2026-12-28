"""Reconcile bounded private Home captures across schema representations.

Read-only offline analysis. No application totals or database records are changed.
"""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path

from report_my_progress_hour_causes import facts, key, event_aliases
from report_my_progress_training_reference import free_reference_keys, duplicate_live_credit_hours, free_subject_reference_keys


def reflection_aliases(source_facts, target_capture, target_rows):
    aliases = {}
    for metric in target_capture['evidence']['metrics']:
        for item in metric['contributions']:
            row = item['record']
            if row.get('source_system') != 'extra_activities':
                continue
            reference = (row.get('source_payload') or {}).get('original_source_ref')
            if not isinstance(reference, str) or not reference.startswith('reflection:'):
                continue
            source_key = ('record', reference, 'extra_activity')
            matches = source_facts['records'].get(source_key, [])
            if len(matches) == 1:
                aliases[key(row, target_rows)] = source_key
    return aliases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--folder', type=Path, required=True)
    parser.add_argument('--baseline-captures', action='store_true')
    parser.add_argument('--deduplicate-reference', action='store_true')
    args = parser.parse_args()
    private = Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups'
    if not args.folder.resolve().is_relative_to(private.resolve()):
        raise ValueError('Private evidence folder required')
    folder = args.folder
    owners = json.loads((folder / 'owners.private.json').read_text())
    raw = {}
    for env in ('production', 'development'):
        raw[env] = defaultdict(dict)
        for row in json.loads((folder / (env + '-raw-ledger.private.json')).read_text()):
            raw[env][row['uuid']][str(row['id'])] = row
        for row in json.loads((folder / (env + '-identity-ledger.private.json')).read_text()):
            raw[env][row['uuid']][str(row['id'])].update(row)
    prefix = 'baseline-' if args.baseline_captures else ''
    reports, outcomes, groups = [], Counter(), Counter()
    for owner in owners:
        captures = {env: json.loads((folder / (prefix + 'hour-causes-' + env) /
                    (owner['reference'] + '.private.json')).read_text()) for env in raw}
        if any(c['status'] != 'projected' for c in captures.values()):
            raise ValueError('Incomplete projection')
        pr, dr = (raw[env][owner['uuid']] for env in ('production', 'development'))
        a = facts(captures['production'], pr)
        aliases = event_aliases(pr, dr)
        aliases.update(reflection_aliases(a, captures['development'], dr))
        b = facts(captures['development'], dr, aliases)
        free, ambiguous = free_reference_keys(pr, dr)
        free |= free_subject_reference_keys(a, captures['development'])
        if any(a['contributions'].get(k, 0) for k in ambiguous):
            raise ValueError('Ambiguous source Free lineage')
        source_free = sum(a['contributions'].get(k, 0) for k in free)
        details = []
        for identity in a['contributions'].keys() | b['contributions'].keys():
            ar, br = a['records'].get(identity, []), b['records'].get(identity, [])
            source = 0 if identity in free else a['contributions'].get(identity, 0)
            target = b['contributions'].get(identity, 0)
            if br and all(r.get('free_course_ref') or r.get('free_component_ref') for r in br):
                target = 0
            difference = target - source
            if abs(difference) < .0001:
                continue
            kinds = sorted({r.get('kind', '') for r in ar + br})
            group = 'assignment' if (any('assignment' in k for k in kinds) or
                any(r.get('component_type') == 'assignment' for r in ar + br)) else (
                identity[1] if identity[0] == 'source' else '/'.join(kinds))
            details.append({'identity': identity, 'group': group, 'seconds': difference,
                            'source_records': ar, 'development_records': br})
        delta = (captures['development']['home']['otjh']['actual'] -
                 captures['production']['home']['otjh']['actual'] + source_free / 3600)
        adjustment = b['adjustment_hours'] - a['adjustment_hours']
        duplicate = duplicate_live_credit_hours(captures['production'], a) if args.deduplicate_reference else 0
        delta += duplicate
        adjustment += duplicate
        if abs(sum(r['seconds'] for r in details) / 3600 + adjustment - delta) > .0003:
            raise ValueError('Training contribution reconciliation failed')
        status = 'equal' if abs(delta) <= .00022 else 'development_higher' if delta > 0 else 'production_higher'
        outcomes[status] += 1
        positive = defaultdict(float)
        for row in details:
            if row['seconds'] > 0:
                positive[row['group']] += row['seconds'] / 3600
        if adjustment > .0001:
            positive['home_adjustment'] += adjustment
        groups.update(positive.keys())
        reports.append({'reference': owner['reference'], 'delta_hours': delta, 'status': status,
                        'positive_groups_hours': dict(positive), 'adjustment_hours': adjustment,
                        'source_duplicate_hours_excluded': duplicate,
                        'assignment_net_hours': sum(r['seconds'] for r in details if r['group'] == 'assignment') / 3600,
                        'details': details})
    suffix = 'remaining-hours-deduplicated' if args.deduplicate_reference else 'remaining-hours'
    (folder / (prefix + suffix + '.private.json')).write_text(json.dumps(reports))
    print(json.dumps({'owners': len(reports), 'outcomes': dict(outcomes),
                      'overlapping_positive_groups': dict(groups)}))


if __name__ == '__main__':
    main()
