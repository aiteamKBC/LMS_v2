"""Explain captured Home hour differences without changing application data."""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path


def number(value):
    return float(value or 0)


def allocated_seconds(record):
    if record.get('kind') == 'weekly_page_reading':
        segments = [r for r in record.get('segments', []) if r.get('actual_seconds') is not None]
        if segments:
            return sum(number(r['actual_seconds']) for r in segments)
    if record.get('completion_only'):
        return 0
    return number(record.get('actual_seconds'))


def key(record, raw):
    stored = raw.get(str(record.get('id')), record)
    if stored.get('source_system') and stored.get('source_activity_id'):
        return ('source', str(stored['source_system']), str(stored['source_activity_id']), str(stored.get('source_attempt_key') or ''))
    return ('record', str(record.get('id')), str(record.get('kind')))


def native_event(record):
    if record.get('source_system') or not record.get('submitted_at'):
        return None
    reference = (('quiz', str(record['quiz_ref']))
                 if record.get('kind') in ('quiz', 'quiz_reading') and record.get('quiz_ref')
                 else ('component', record.get('component_ref')))
    if not reference[1]:
        return None
    return (record.get('kind'), *reference, record['submitted_at'], record.get('started_at'))


def event_aliases(source, target):
    by_event = defaultdict(list)
    existing = {key(r, source) for r in source.values()}
    for row in source.values():
        identity = native_event(row)
        if identity:
            by_event[identity].append(key(row, source))
    aliases = {}
    for row in target.values():
        target_key = key(row, target)
        matches = by_event.get(native_event(row), [])
        if target_key not in existing and len(matches) == 1:
            aliases[target_key] = matches[0]
    return aliases


def facts(capture, raw, aliases=None):
    aliases = aliases or {}
    evidence = capture['evidence']
    overlay = evidence['canonical_overlay'][-1]
    base = number(overlay['after']['actual'])
    matching = [m for m in evidence['metrics'] if abs(number(m['otjh']['actual']) - base) < 0.00011]
    if not matching:
        raise ValueError('No exact contribution capture for the final Home base')
    # Exact repetition is harmless; divergent matching inputs require review.
    chosen = matching[-1]
    if len({json.dumps(m['contributions'], sort_keys=True) for m in matching}) != 1:
        raise ValueError('Ambiguous metrics call')
    contributions = defaultdict(float)
    records = defaultdict(list)
    for item in chosen['contributions']:
        identity = key(item['record'], raw)
        identity = aliases.get(identity, identity)
        contributions[identity] += number(item['seconds'])
        records[identity].append(item['record'])
    if abs(sum(contributions.values()) / 3600 - base) > 0.00011:
        raise ValueError('Base sum does not reconcile')
    free_native = 0
    free_hours = evidence.get('free_hours', [])
    if free_hours:
        if len(free_hours) != 1:
            raise ValueError('Unexpected Free hours call count')
        free = free_hours[0]
        native = {(r['course'], r['component']): number(r['seconds']) for r in free['native']}
        represented, seen, historical = set(), set(), 0
        for record in free['records']:
            if not (record.get('free_course_ref') or record.get('free_component_ref')) or record.get('accepted') is not True:
                continue
            seconds = allocated_seconds(record)
            has_duration = record.get('actual_seconds') is not None
            if record.get('completion_only'):
                has_duration = False
            if record.get('kind') == 'weekly_page_reading':
                has_duration |= any(r.get('actual_seconds') is not None for r in record.get('segments', []))
            if not has_duration or record.get('id') in seen:
                continue
            if record.get('id') is not None:
                seen.add(record['id'])
            historical += seconds
            identity = key(record, raw)
            identity = aliases.get(identity, identity)
            contributions[identity] += seconds
            records[identity].append(record)
            course, component = record.get('free_course_ref'), record.get('free_component_ref')
            if component:
                represented.update(k for k in native if k[1] == component and (not course or k[0] == course))
        free_native = sum(v for k, v in native.items() if k not in represented)
        if abs(historical + free_native - number(free['combined_seconds'])) > 0.0001:
            raise ValueError('Free contribution sum does not reconcile')
        if abs(number(capture['home']['otjh']['freeCourseActual']) - number(free['combined_seconds']) / 3600) > 0.00011:
            raise ValueError('Free service total differs')
    adjustment = number(capture['home']['otjh']['actual']) - base
    total = number(capture['home']['otjh']['actual']) + number(capture['home']['otjh'].get('freeCourseActual'))
    if abs(sum(contributions.values()) / 3600 + free_native / 3600 + adjustment - total) > 0.00022:
        raise ValueError('Full Home total does not reconcile')
    return {'contributions': contributions, 'records': records, 'free_native_seconds': free_native,
            'adjustment_hours': adjustment, 'base_hours': base, 'total_hours': total,
            'monthly_override': bool(evidence.get('monthly_overlay'))}


def stored_index(rows, aliases=None):
    aliases = aliases or {}
    result = defaultdict(list)
    for row in rows.values():
        identity = key(row, rows)
        result[aliases.get(identity, identity)].append(row)
    return result


def cause(identity, source_rows, target_rows, projected_target):
    a, b = source_rows.get(identity, []), target_rows.get(identity, [])
    if len(a) > 1 or len(b) > 1:
        return 'ambiguous_saved_identity'
    p, d = (a[0] if a else None), (b[0] if b else None)
    if p and d:
        if p.get('deleted_at') and not d.get('deleted_at'):
            return 'source_retired_dev_active'
        if p.get('accepted') is not True and d.get('accepted') is True:
            return 'source_unaccepted_dev_accepted'
        if number(d.get('actual_seconds')) > number(p.get('actual_seconds')):
            return 'higher_saved_dev_duration'
        if any(d.get(k) != p.get(k) for k in ('reported_time', 'claimed_seconds', 'verified_seconds', 'expected_otjh')):
            return 'different_saved_native_timing'
        return 'same_saved_record_different_projection'
    if d and not p:
        return 'saved_only_in_development'
    kinds = {r.get('kind') for r in projected_target}
    if kinds == {'attendance'}:
        return 'additional_projected_attendance'
    return 'additional_projected_record'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--folder', type=Path, required=True)
    args = parser.parse_args()
    folder = args.folder.resolve()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not folder.is_relative_to(private):
        raise ValueError('Restricted private evidence required')
    scope = json.loads((folder / 'owners.private.json').read_text())
    raw = {}
    for env in ('production', 'development'):
        by_owner = defaultdict(dict)
        for row in json.loads((folder / (env + '-raw-ledger.private.json')).read_text()):
            by_owner[row['uuid']][str(row['id'])] = row
        for identity in json.loads((folder / (env + '-identity-ledger.private.json')).read_text()):
            original = by_owner[identity['uuid']][str(identity['id'])]
            if any(identity[k] != original[k] for k in ('actual_seconds', 'accepted', 'deleted_at')):
                raise ValueError('Saved evidence changed between read-only snapshots')
            original.update(identity)
        raw[env] = by_owner
    outcomes, patterns, overlap = Counter(), Counter(), Counter()
    reports = []
    for owner in scope:
        paths = {env: folder / ('hour-causes-' + env) / (owner['reference'] + '.private.json') for env in raw}
        if not all(p.exists() for p in paths.values()):
            outcomes['pending'] += 1
            continue
        captures = {env: json.loads(path.read_text()) for env, path in paths.items()}
        if any(r['status'] != 'projected' for r in captures.values()):
            outcomes['projection_blocked'] += 1
            continue
        try:
            aliases = event_aliases(raw['production'][owner['uuid']], raw['development'][owner['uuid']])
            a = facts(captures['production'], raw['production'][owner['uuid']])
            b = facts(captures['development'], raw['development'][owner['uuid']], aliases)
        except ValueError as error:
            outcomes['attribution_blocked'] += 1
            reports.append({'reference': owner['reference'], 'error': str(error)})
            continue
        delta = b['total_hours'] - a['total_hours']
        outcomes['still_development_higher' if delta > 0.00011 else 'now_equal' if abs(delta) <= 0.00011 else 'now_production_higher'] += 1
        source_index = stored_index(raw['production'][owner['uuid']])
        target_index = stored_index(raw['development'][owner['uuid']], aliases)
        positive, negative, details = defaultdict(float), 0, []
        for identity in a['contributions'].keys() | b['contributions'].keys():
            difference = b['contributions'].get(identity, 0) - a['contributions'].get(identity, 0)
            if abs(difference) <= 0.0001:
                continue
            if difference > 0:
                reason = cause(identity, source_index, target_index, b['records'].get(identity, []))
                positive[reason] += difference / 3600
                details.append({'identity': identity, 'cause': reason, 'extra_seconds': difference,
                    'source_raw': source_index.get(identity), 'target_raw': target_index.get(identity),
                    'source_projected': a['records'].get(identity), 'target_projected': b['records'].get(identity)})
            else:
                negative += difference / 3600
        native_delta = (b['free_native_seconds'] - a['free_native_seconds']) / 3600
        adjust_delta = b['adjustment_hours'] - a['adjustment_hours']
        if native_delta > 0.00011:
            positive['free_native_completion_awards'] += native_delta
        else:
            negative += native_delta
        if adjust_delta > 0.00011:
            positive['monthly_overlay_difference' if b['monthly_override'] else 'live_attendance_supplement_difference'] += adjust_delta
        else:
            negative += adjust_delta
        if abs(sum(positive.values()) + negative - delta) > 0.0003:
            raise ValueError('Attributed difference does not reproduce final totals')
        pattern = tuple(sorted(positive))
        patterns[pattern] += 1
        overlap.update(pattern)
        reports.append({'reference': owner['reference'], 'baseline_delta': owner['baseline']['development_total_completed'] - owner['baseline']['production_total_completed'],
            'exact_native_event_aliases': len(aliases),
            'source_total': a['total_hours'], 'target_total': b['total_hours'], 'delta_hours': delta,
            'positive_causes_hours': positive, 'negative_offsets_hours': negative, 'details': details,
            'source_adjustment': a['adjustment_hours'], 'target_adjustment': b['adjustment_hours'],
            'source_free_native_hours': a['free_native_seconds'] / 3600, 'target_free_native_hours': b['free_native_seconds'] / 3600})
    summary = {'scope': len(scope), 'outcomes': dict(outcomes), 'overlapping_cause_counts': dict(overlap),
               'exclusive_cause_patterns': [{'causes': list(k), 'learners': v} for k, v in patterns.items()],
               'database_writes': False}
    dominant, grouped_overlap, multiple, total = Counter(), Counter(), 0, 0
    for report in reports:
        if 'positive_causes_hours' not in report:
            continue
        groups = defaultdict(float)
        for reason, hours in report['positive_causes_hours'].items():
            attendance = reason in {'additional_projected_attendance', 'live_attendance_supplement_difference'}
            if reason == 'same_saved_record_different_projection':
                matching = [d for d in report['details'] if d['cause'] == reason]
                attendance = bool(matching) and all(
                    r.get('actual_basis') == 'live_attendance_credit'
                    for d in matching for r in d.get('target_projected', []))
            groups['attendance_calculation' if attendance else reason] += hours
        if groups:
            report['dominant_cause'] = max(groups, key=groups.get)
            report['grouped_positive_hours'] = dict(groups)
            dominant[report['dominant_cause']] += 1
            grouped_overlap.update(groups.keys())
            multiple += len(groups) > 1
            total += report['delta_hours']
    summary.update(dominant_cause_counts=dict(dominant), overlapping_group_counts=dict(grouped_overlap),
                   learners_with_multiple_groups=multiple, total_excess_hours=round(total, 4))
    (folder / 'attributed-causes.private.json').write_text(json.dumps(reports, default=str), encoding='utf-8')
    (folder / 'attributed-summary.json').write_text(json.dumps(summary), encoding='utf-8')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
