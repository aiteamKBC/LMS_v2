"""Compare actual Training Plan hours, excluding the retained Dev Free lineage.

No totals are adjusted in the application. Source Free time is identified only
through exact ledger lineage or a unique matching native event in the private
inventory. Per-owner evidence remains outside the repository.
"""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
from report_my_progress_hour_causes import facts, key, event_aliases, native_event


def free_reference_keys(source, target):
    # Only active source progress can contribute to the captured Home total.
    # A retired predecessor with the same lineage must not make its one active
    # successor ambiguous; two active candidates still require separate proof.
    active = {identity: row for identity, row in source.items() if not row.get('deleted_at')}
    aliases = event_aliases(active, target)
    by_key = defaultdict(list)
    for row in active.values():
        by_key[key(row, source)].append(row)
    free, ambiguous = set(), set()
    for row in target.values():
        if not row.get('free'):
            continue
        identity = aliases.get(key(row, target), key(row, target))
        matches = by_key[identity]
        if not matches:
            continue
        if len(matches) != 1:
            ambiguous.add(identity)
            continue
        if identity[0] == 'record' and (not native_event(row) or native_event(row) != native_event(matches[0])):
            ambiguous.add(identity)
            continue
        free.add(identity)
    return free, ambiguous


def free_subject_reference_keys(source_facts, target_capture):
    """Exact original attempt UUID and saved timing on the same captured owner."""
    attempts = target_capture.get('evidence', {}).get('free_subject_attempts', [])
    by_id = {str(r['id']): r for r in attempts if r.get('free_component_ref')}
    if len(by_id) != len(attempts):
        raise ValueError('Ambiguous Free subject attempt evidence')
    result = set()
    for identity, records in source_facts['records'].items():
        if len(records) != 1:
            continue
        payload = records[0].get('source_payload') or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                continue
        if not isinstance(payload, dict):
            continue
        match = by_id.get(str(payload.get('subject_attempt_id')))
        if match and payload.get('studyTime') and payload['studyTime'] == match.get('study_time'):
            result.add(identity)
    return result


def duplicate_live_credit_hours(capture, source):
    """Exclude only a fully proved duplicate occurrence supplement in the reference.

    An exact occurrence must already contribute its full hours to the canonical
    total. A missing module link then lets the source supplement add it again.
    Ambiguous, partial or unreconciled evidence is deliberately left unchanged.
    """
    extra = source['adjustment_hours']
    if extra <= 0:
        return 0
    proofs = []
    for supplement in capture['evidence'].get('supplements', []):
        before, after = supplement['before'], supplement['after']
        delta = sum(value['hours']['actual'] - before[k]['hours']['actual'] for k, value in after.items())
        if abs(delta - extra) > .00011:
            continue
        records, seen, proved = supplement['records'], set(), 0
        for credit in supplement['credits']:
            component, module = credit['componentId'], credit['moduleId']
            if component in seen or module not in before or credit.get('otjhFrozen') or credit['hours'] <= 0:
                continue
            seen.add(component)
            occurrence = credit.get('occurrenceId')
            saved = [r for r in records if occurrence and r.get('attendance_occurrence_id') == occurrence]
            if not saved or any(r.get('module_ref') or r.get('accepted') is not True for r in saved):
                continue
            component_ids = credit.get('creditComponentIds') or [component]
            if any(r.get('component_ref') in component_ids and
                   (r.get('actual_basis') == 'staff:module-progress' or
                    (r.get('accepted') is True and r.get('actual_seconds'))) for r in records):
                continue
            canonical_hours = 0
            for identity, group in source['records'].items():
                if len(group) == 1 and group[0].get('attendance_occurrence_id') == occurrence:
                    canonical_hours += source['contributions'][identity] / 3600
            saved_hours = sum(float(r.get('actual_seconds') or 0) for r in saved) / 3600
            if abs(canonical_hours - credit['hours']) < .00011 and abs(saved_hours - credit['hours']) < .00011:
                proved += credit['hours']
        if abs(proved - extra) < .00011:
            proofs.append(proved)
    return extra if proofs else 0


def training_comparison(source_capture, target_capture, source_rows, target_rows, *, deduplicate=False):
    source = facts(source_capture, source_rows)
    free, ambiguous = free_reference_keys(source_rows, target_rows)
    free |= free_subject_reference_keys(source, target_capture)
    if any(source['contributions'].get(k, 0) for k in ambiguous):
        raise ValueError('Ambiguous Free Course lineage contributes source hours')
    excluded = sum(value for k, value in source['contributions'].items() if k in free) / 3600
    duplicate = duplicate_live_credit_hours(source_capture, source) if deduplicate else 0
    reference = source_capture['home']['otjh']['actual'] - excluded - duplicate
    actual = target_capture['home']['otjh']['actual']
    delta = actual - reference
    return {'source_training': reference, 'development_training': actual,
            'source_free_excluded': excluded, 'source_duplicate_hours_excluded': duplicate,
            'raw_delta': delta - duplicate, 'delta': delta,
            'status': 'equal' if abs(delta) <= 0.00022 else 'development_higher' if delta > 0 else 'production_higher'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--current', type=Path, required=True)
    parser.add_argument('--deduplicate-reference', action='store_true')
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if any(not p.resolve().is_relative_to(private) for p in (args.baseline, args.current)):
        raise ValueError('Private evidence folders required')
    owners = json.loads((args.baseline / 'owners.private.json').read_text())
    if json.loads((args.current / 'owners.private.json').read_text()) != owners:
        raise ValueError('Owner scope changed')
    raw = {}
    for env in ('production', 'development'):
        by_owner = defaultdict(dict)
        for row in json.loads((args.baseline / (env + '-raw-ledger.private.json')).read_text()):
            by_owner[row['uuid']][str(row['id'])] = row
        for row in json.loads((args.baseline / (env + '-identity-ledger.private.json')).read_text()):
            by_owner[row['uuid']][str(row['id'])].update(row)
        raw[env] = by_owner
    counts, reports = Counter(), []
    for owner in owners:
        filename = owner['reference'] + '.private.json'
        paths = {env: args.current / ('hour-causes-' + env) / filename for env in raw}
        if not all(path.exists() for path in paths.values()):
            counts['pending'] += 1
            continue
        captures = {env: json.loads(path.read_text()) for env, path in paths.items()}
        if any(c['status'] != 'projected' for c in captures.values()):
            counts['projection_blocked'] += 1
            continue
        prior = json.loads((args.baseline / 'hour-causes-development' / filename).read_text())
        try:
            comparison = training_comparison(captures['production'], captures['development'],
                raw['production'][owner['uuid']], raw['development'][owner['uuid']],
                deduplicate=args.deduplicate_reference)
        except ValueError as error:
            counts['classification_blocked'] += 1
            reports.append({'reference': owner['reference'], 'error': str(error)})
            continue
        before, after = prior['home']['otjh'], captures['development']['home']['otjh']
        comparison.update(reference=owner['reference'],
            free_unchanged=before.get('freeCourseActual') == after.get('freeCourseActual'),
            planned_unchanged=before['planned'] == after['planned'],
            assignments_unchanged=prior['home']['assignments'] == captures['development']['home']['assignments'])
        counts[comparison['status']] += 1
        counts['source_duplicate_owners'] += bool(comparison['source_duplicate_hours_excluded'])
        counts['source_duplicate_hours_excluded'] += comparison['source_duplicate_hours_excluded']
        for field in ('free_unchanged', 'planned_unchanged', 'assignments_unchanged'):
            counts[field] += comparison[field]
        reports.append(comparison)
    prefix = 'training-reference-deduplicated' if args.deduplicate_reference else 'training-reference'
    (args.current / (prefix + '-comparison.private.json')).write_text(json.dumps(reports))
    (args.current / (prefix + '-summary.json')).write_text(json.dumps(dict(counts)))
    print(json.dumps(dict(counts)), flush=True)


if __name__ == '__main__':
    main()
