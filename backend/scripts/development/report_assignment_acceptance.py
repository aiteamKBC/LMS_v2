"""Summarize final database/service evidence without claiming HTTP acceptance."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path

from report_shared_assignment_parity import projection_difference


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def stable(rows):
    return sorted(json.dumps(r, sort_keys=True) for r in rows)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('folder', type=Path)
    folder = parser.parse_args().folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    previous = Path((folder / 'previous-folder.txt').read_text().strip())
    final = folder / 'final-inventory'
    learners = {r['uuid']: r for r in read(final / 'learners.private.json')}
    approved = {r['uuid'] for r in read(previous / 'followup-per-learner.private.json') if r['approved_exception']}
    if len(learners) != 538 or len(approved) != 25:
        raise RuntimeError('Population or approved exceptions changed')
    source, target = {}, {}
    instants = set()
    for environment, output in [('production', source), ('development', target)]:
        for shard in range(4):
            data = read(folder / f'{environment}-{shard}-projection.private.json')
            if output.keys() & data['learners'].keys():
                raise RuntimeError('Overlapping service shards')
            output.update(data['learners']); instants.add(data['as_of'])
        if output.keys() != learners.keys() or {k for k, v in output.items() if v['status'] != 'projected'} != approved:
            raise RuntimeError('Incomplete service population or unexpected service failure')
    if len(instants) != 1:
        raise RuntimeError('Service comparison instants differ')
    stability = {}
    for environment in ('production', 'development'):
        before, after = (read(path / (environment + '-inventory.private.json')) for path in (folder, final))
        stability[environment] = {key: stable(before[key]) == stable(after[key])
                                  for key in ('owners', 'submissions', 'progress', 'plan', 'catalogue')}
        if any(r['uuid'] in approved for key in ('submissions', 'progress', 'plan') for r in after[key]):
            raise RuntimeError('Approved empty exception changed')
    source_hashes = read(folder / 'service-source-hashes.json')
    stability['local_source'] = {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() == value
                                 for name, value in source_hashes.items()}
    rows = [{'uuid': uuid, 'reference': learner['reference'], 'approved_exception': uuid in approved,
             'comparison': projection_difference(source[uuid], target[uuid]),
             'submission_differences': learner['differences']} for uuid, learner in learners.items()]
    counts = Counter()
    for row in rows:
        if row['approved_exception']: continue
        delta = row['comparison']
        counts['counts_match' if delta['counts_equal'] else 'counts_differ'] += 1
        counts['availability_differences'] += bool(delta['production_only_components'] or delta['development_only_components'])
        counts['schedule_differences'] += bool(delta['schedule_differences'])
        counts['reporting_period_differences'] += not delta['period_equal']
        counts['duplicate_native_rows'] += delta['duplicate_native_rows']
    references = []
    attachment_counts = {}
    for environment in ('production', 'development'):
        value = read(folder / (environment + '-attachments.private.json'))
        attachment_counts[environment] = dict(Counter(r['status'] for r in value['references']))
        references.append({(r['uuid'], r['submission'], r.get('filename')):
                           {**r, 'matches': sorted(r.get('matches', []), key=lambda item: item['id'])}
                           for r in value['references']})
    a, b = references
    differences = [{'source': a.get(key), 'development': b.get(key)} for key in a.keys() | b.keys() if a.get(key) != b.get(key)]
    receipt = read(folder / 'commit.json'); rehearsal = read(folder / 'rehearsal.json')
    if not (receipt['status'] == rehearsal['status'] == 'PASS' and receipt['committed']
            and rehearsal['rollback_verified'] and receipt['manifest_digest'] == rehearsal['manifest_digest']):
        raise RuntimeError('Submission commit lacks matching rehearsal')
    lineage_path = folder / 'evidence-lineage-commit.json'
    lineage = read(lineage_path) if lineage_path.exists() else {
        'status': 'BLOCKED: awaiting coordinated quiet Dev verification window',
        **read(folder / 'evidence-lineage-blocked.json')}
    result = {'ticket': 'OPEN', 'shared_learners': len(learners), 'approved_exceptions_preserved': len(approved),
              'submission_inventory': read(final / 'summary.json')['submission_comparison'],
              'submission_preservation': read(folder / 'submission-preservation.json'),
              'new_submission_repairs': receipt['submissions'], 'total_verified_submission_repairs': 81,
              'service_counts': dict(counts), 'service_as_of': next(iter(instants)),
              'stability': stability, 'service_snapshot_stable': all(all(v.values()) for v in stability.values()),
              'attachment_metadata_states': attachment_counts, 'attachment_reference_differences': len(differences),
              'evidence_lineage_repair': lineage, 'attachment_bytes': 'BLOCKED: storage endpoint and authorized read-only connection',
              'authenticated_api_ui': read(folder / 'authenticated-acceptance-diagnostic.json'),
              'production_writes': False, 'deployment': 'NOT PERFORMED'}
    for name, value in [('acceptance-summary.json', result), ('acceptance-per-learner.private.json', rows),
                        ('attachment-reference-differences-final.private.json', differences)]:
        (folder / name).write_text(json.dumps(value, indent=2), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
