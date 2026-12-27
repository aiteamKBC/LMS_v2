"""Read-only comparison of private Home captures; never certifies uncaptured owners.

Current Dev planned hours are intentionally not compared with Production.
Different capture snapshots and the pinned reference-code limitation remain
visible in the report. Module identity differences are evidence, not permission
to recreate a course or to declare unmatched activities equivalent.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from apply_completed_hours_correction import connect
from restore_production_plan_coverage import secure_folder


def captures(root, environment, labels):
    result = {}
    for label in labels:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', label):
            raise ValueError('Invalid capture label')
        for path in (root / environment / label).glob('*.json'):
            if not re.fullmatch(r'[a-f0-9]{12}', path.stem):
                continue
            row = json.loads(path.read_text(encoding='utf-8'))
            if row['reference'] != path.stem or row['environment'] != environment:
                raise ValueError('Capture identity mismatch')
            previous = result.get(path.stem)
            if previous is None or row['captured_at'] > previous['captured_at']:
                result[path.stem] = row
    return result


def close_hours(a, b):
    # Four-decimal service fields can acquire one rounding unit when split.
    return a is not None and b is not None and abs(a - b) <= 0.00011


def count_match(a, b):
    return (isinstance(a, dict) and isinstance(b, dict)
            and all(type(row.get(key)) is int and row[key] >= 0
                    for row in (a, b) for key in ('completed', 'total'))
            and a == b and a['completed'] <= a['total'])


def compare(source, target):
    if source.get('status') != 'projected' or target.get('status') != 'projected':
        return {'state': 'projection_blocked'}
    a, b = source['home'], target['home']
    ao, bo = a['otjh'], b['otjh']
    training, free = bo.get('actual'), bo.get('freeCourseActual')
    total = training + free if training is not None and free is not None else None
    modules = []
    for capture in (source, target):
        items = capture.get('diagnostic', {}).get('module_counts')
        if items is None or len({item['id'] for item in items}) != len(items):
            return {'state': 'missing_or_duplicate_module_evidence'}
        modules.append({item['id']: item for item in items})
    am, bm = modules
    common = set(am) & set(bm)
    changed = [key for key in sorted(common) if am[key] != bm[key]]
    return {
        'state': 'compared',
        'total_completed_match': close_hours(ao.get('actual'), total),
        'submitted_match': close_hours(ao.get('submitted'), bo.get('submitted')),
        'production_total_completed': ao.get('actual'),
        'development_training': training, 'development_free': free,
        'development_total_completed': total,
        'development_planned_retained': bo.get('planned'),
        'assignments_match': count_match(a.get('assignments'), b.get('assignments')),
        # ProgressCard uses useLectureProgress, not this legacy Home aggregate.
        'unused_home_lecture_aggregate_match': count_match(a.get('lectures'), b.get('lectures')),
        'common_module_count': len(common), 'different_common_modules': changed,
        'source_only_modules': sorted(set(am) - set(bm)),
        'development_only_modules': sorted(set(bm) - set(am)),
        'unpartitioned_production_activities': a.get('activities'),
        'development_training_activities': b.get('activities'),
        'source_capture': source['captured_at'], 'target_capture': target['captured_at'],
        'source_label': source['run_label'], 'target_label': target['run_label'],
        'source_fingerprint': source['source_fingerprint'],
        'target_fingerprint': target['source_fingerprint'],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--labels', nargs='+', required=True)
    args = parser.parse_args()
    root = Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups/home-parity-20261214'
    datasets = {side: captures(root, side, args.labels) for side in ('production', 'development')}
    populations = {}
    for side in datasets:
        db = connect(side)
        try:
            owners = db.execute('SELECT uuid::text,enrolment_id,learner_type FROM ONLY "Learner".learners').fetchall()
            if any(not row['uuid'] for row in owners) or len({row['uuid'] for row in owners}) != len(owners):
                raise ValueError('Ambiguous population identity')
            populations[side] = {row['uuid']: row for row in owners}
        finally:
            db.rollback()
            db.close()
    source, target = populations['production'], populations['development']
    shared = sorted(set(source) & set(target))
    refs = {uuid: hashlib.sha256(uuid.encode()).hexdigest()[:12] for uuid in shared}
    if len(set(refs.values())) != len(refs):
        raise ValueError('Capture reference collision')
    counts, results = Counter(), []
    for uuid in shared:
        ref = refs[uuid]
        a, b = datasets['production'].get(ref), datasets['development'].get(ref)
        prerequisite = any(not owners[uuid]['enrolment_id'] or owners[uuid]['learner_type'] not in
                           ('apprenticeship', 'commercial') for owners in (source, target))
        result = compare(a, b) if a and b else {'state': 'awaiting_capture'}
        result.update(reference=ref, identity_prerequisite=prerequisite)
        counts[result['state']] += 1
        counts['identity_prerequisite'] += prerequisite
        if result['state'] == 'compared' and not prerequisite:
            counts['eligible_compared'] += 1
            for field in ('total_completed_match', 'submitted_match', 'assignments_match'):
                counts[field] += result[field]
            counts['common_module_counts_match'] += not result['different_common_modules']
            counts['module_identity_partition_needed'] += bool(result['source_only_modules'] or result['development_only_modules'])
        results.append(result)
    folder = secure_folder('my-progress-reconciliation')
    (folder / 'per-learner.private.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    report = {'shared_learners': len(shared), 'development_only_preserved': len(set(target) - set(source)),
        'production_only_not_imported': len(set(source) - set(target)), 'counts': dict(counts),
        'final_state_certified': False, 'authenticated_browser_verified': False,
        'reference_is_local_pinned_code_not_deployed_attestation': True,
        'different_snapshot_runs_require_postrepair_overlay': True,
        'raw_production_training_counts_include_free_courses': True,
        'attendance_requires_separate_lecture_progress_capture': True,
        'private_report': folder.name, 'database_writes': False}
    (folder / 'summary.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__}))
        raise SystemExit(1)
