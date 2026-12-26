"""Produce a complete private discrepancy ledger without treating holds as exceptions."""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(folder, name, value):
    (folder / name).write_text(json.dumps(value, default=str, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('baseline', type=Path)
    args = parser.parse_args()
    folder, baseline = args.folder.resolve(), args.baseline.resolve()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not folder.is_relative_to(private) or not baseline.is_relative_to(private):
        raise RuntimeError('Restricted evidence folders required')
    previous = read(baseline / 'per-learner-reconciliation.private.json')
    latest = read(folder / 'learners.private.json')
    lineage = {env: read(folder / (env + '-lineage.private.json')) for env in ('production', 'development')}
    classification = {(r['uuid'], r['component']): r['classification'] for r in read(baseline / 'availability-classification.private.json')}
    indices = {}
    for env, data in lineage.items():
        plans, modules, evidence, revisions = (defaultdict(list) for _ in range(4))
        for r in data['plans']:
            modules[(r['uuid'], r['module_record']['curriculum_module_id'])].append(r)
            if r['component_record']:
                plans[(r['uuid'], r['component_record']['curriculum_component_id'])].append(r)
        for r in data['evidence']:
            evidence[r['uuid']].append(r['record'])
        for r in data['revisions']:
            revisions[r['record']['entity_id']].append(r['record'])
        extension = read(folder / (env + '-saved-week-lineage.private.json'))
        for r in extension['revisions']:
            if r['record'] not in revisions[r['record']['entity_id']]:
                revisions[r['record']['entity_id']].append(r['record'])
        indices[env] = {'components': {r['record']['id']: r['record'] for r in data['components']},
                        'weeks': {r['record']['id']: r['record'] for r in data['weeks'] + extension['weeks']},
                        'plans': plans, 'modules': modules, 'evidence': evidence, 'revisions': revisions}
    availability, counts = [], []
    for row in previous:
        comparison = row['after'].get('projection_comparison', {})
        cases = []
        for side, key in (('production', 'production_only_components'), ('development', 'development_only_components')):
            for component in comparison.get(key, []):
                reason = classification.get((row['uuid'], component)) if side == 'production' else 'module_not_owned_in_production'
                evidence = {}
                for env, idx in indices.items():
                    definition = idx['components'].get(component)
                    plans = idx['plans'][(row['uuid'], component)]
                    module = definition.get('module_catalogue_id') if definition else None
                    revisions = idx['revisions'][component]
                    evidence[env] = {'definition': definition,
                        'owned_component_rows': plans,
                        'owns_authored_module': bool(idx['modules'].get((row['uuid'], module))),
                        'component_revision_count': len(revisions),
                        'last_component_revision': revisions[-1] if revisions else None,
                        'saved_weeks': [{'definition': idx['weeks'].get(p['week_record']['curriculum_week_id']),
                                         'revisions': idx['revisions'][p['week_record']['curriculum_week_id']]}
                                        for p in plans]}
                if side == 'development' and evidence['production']['owns_authored_module']:
                    raise RuntimeError('Dev-only root cause no longer matches evidence')
                cases.append({'component': component, 'visible_only_in': side, 'cause': reason, 'evidence': evidence,
                    'disposition': 'HELD: restore/delete/reassign would change curriculum ownership or visibility; approval provenance unresolved'})
        if cases or comparison.get('schedule_differences'):
            availability.append({'reference': row['reference'], 'uuid': row['uuid'], 'cases': cases,
                                 'schedule_differences': comparison.get('schedule_differences', [])})
        if comparison and not comparison['counts_equal']:
            counts.append({'reference': row['reference'], 'uuid': row['uuid'],
                'production': row['after']['production_dashboard'], 'development': row['after']['development_dashboard'],
                'availability_causes': dict(Counter(r['cause'] for r in cases)),
                'submission_cases': row['after']['submission_differences'],
                'period_equal': comparison['period_equal'], 'disposition': 'OPEN; no count override'})
    submissions = []
    held = {r['id']: r['reason'] for r in read(baseline / 'repair-held.private.json')}
    for learner in latest:
        for diff in learner['differences']:
            sid = diff['id']
            a = lineage['production']['submissions'].get(sid)
            b = lineage['development']['submissions'].get(sid)
            case = {'reference': learner['reference'], 'uuid': learner['uuid'], **diff, 'source': a, 'target': b}
            if not a:
                cause = 'Dev-only learner submission; no Production counterpart; preserve learner work'
            elif not b:
                cause = held.get(sid, 'Missing canonical submission; dependency verification required')
            else:
                x, y = a['row'], b['row']
                f, g = x.get('full_submission') or {}, y.get('full_submission') or {}
                changed = sorted(k for k in f.keys() | g.keys() if f.get(k) != g.get(k))
                case['payload_changed_keys'] = changed
                if x['status'] == y['status'] == 'draft' and changed == ['assignmentElapsedSeconds']:
                    cause = 'Newer Production autosave timer; learner content identical'
                elif x['status'] == y['status'] == 'draft' and set(changed) <= {'assignmentElapsedSeconds', 'weekTitle'}:
                    cause = 'Newer autosave plus changed week title; preserve curriculum display decisions pending verification'
                elif x['status'] == y['status'] == 'draft' and set(changed) <= {'assignmentElapsedSeconds', 'monthlyAssignment'}:
                    mf, mg = f.get('monthlyAssignment') or {}, g.get('monthlyAssignment') or {}
                    keys = sorted(k for k in mf.keys() | mg.keys() if mf.get(k) != mg.get(k))
                    case['monthly_payload_changed_keys'] = keys
                    cause = 'Newer autosave plus wizard step' if keys == ['step'] else 'Divergent unreviewed learner work; source audit lacks full content snapshots'
                elif y.get('progress_entry_id'):
                    history = f.get('assignmentAttemptHistory') or []
                    case['source_attempts'] = history
                    cause = 'Same earlier answer marked rejected in Production history but accepted in canonical Dev; current Production attempt differs'
                elif x['status'] == 'accepted':
                    cause = 'Production accepted / Dev draft; attachment identities ambiguous; cannot restore dangling evidence'
                else:
                    cause = 'Divergent unreviewed learner work; source audit lacks full content snapshots'
            case['cause'] = cause
            case['disposition'] = 'HELD unless a successful exact rehearsal and commit receipt proves repair'
            case['source_revisions'] = indices['production']['revisions'][sid]
            submissions.append(case)
    attachments = []
    for env in ('production', 'development'):
        audit = read(folder / (env + '-attachments.private.json'))
        subs = {r['id']: r for r in audit['submissions']}
        for reference in audit['references']:
            if reference['status'] == 'resolved':
                continue
            matches = reference.get('matches', [])
            wide = [r for r in indices[env]['evidence'][reference['uuid']] if r['original_filename'] == reference.get('filename')]
            cause = ('multiple_distinct_objects_same_filename' if len({r['blob_name'] for r in matches}) > 1 else
                     'duplicate_metadata_same_object' if matches else
                     'filename_found_outside_submission_activity' if wide else 'owner_filename_metadata_missing')
            attachments.append({'environment': env, **reference, 'cause': cause,
                'owner_filename_candidates': wide, 'embedded_evidence': subs[reference['submission']]['embedded_evidence'],
                'disposition': 'HELD: filename alone cannot select/reassign an evidence object; object access also blocked'})
    if len(counts) != 30 or len(availability) != 56 or len({r['uuid'] for r in submissions}) != 21:
        raise RuntimeError('Starting discrepancy population drifted; rebase explicitly')
    save(folder, 'count-cases.private.json', counts)
    save(folder, 'availability-cases.private.json', availability)
    save(folder, 'submission-cases.private.json', submissions)
    save(folder, 'attachment-cases.private.json', attachments)
    summary = {'status': 'OPEN', 'count_cases_investigated': len(counts), 'availability_learners_investigated': len(availability),
        'availability_occurrence_causes': dict(Counter(c['cause'] for r in availability for c in r['cases'])),
        'schedule_differences_on_shared_assignments': sum(len(r['schedule_differences']) for r in availability),
        'submission_learners_investigated': len({r['uuid'] for r in submissions}),
        'submission_causes': dict(Counter(r['cause'] for r in submissions)),
        'attachment_occurrence_causes': {env: dict(Counter(r['cause'] for r in attachments if r['environment'] == env)) for env in lineage},
        'additional_approved_exceptions': 0, 'database_writes_by_report': False}
    save(folder, 'investigation-summary.json', summary)
    print(json.dumps(summary), flush=True)


if __name__ == '__main__':
    main()
