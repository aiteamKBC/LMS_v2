"""Summarize private all-learner lecture projections without exposing identities."""
import argparse
from collections import Counter
import json
from pathlib import Path


def load(folder, environment):
    rows = {}
    for path in sorted(folder.glob(environment + '-[0-9]*.private.json')):
        incoming = json.loads(path.read_text())['learners']
        if rows.keys() & incoming.keys():
            raise RuntimeError('Overlapping audit shards')
        rows.update(incoming)
    if not rows and (folder / (environment + '.private.json')).exists():
        rows = json.loads((folder / (environment + '.private.json')).read_text())['learners']
    return rows


def compare(source, development):
    counts = Counter()
    differences = {}
    for uuid in source.keys() & development.keys():
        a, b = source[uuid], development[uuid]
        if a['status'] != 'verified' or b['status'] != 'verified':
            counts['unverified'] += 1
            differences[uuid] = {'status': 'blocked', 'source': a, 'development': b}
            continue
        af = {r['identity']: r for r in a['facts']}
        bf = {r['identity']: r for r in b['facts']}
        changed = [{'source': af[k], 'dev': bf[k]} for k in af.keys() & bf.keys()
                   if af[k]['outcome'] != bf[k]['outcome']]
        same = a['summary']['programme'] == b['summary']['programme']
        counts['programme_matches' if same else 'programme_differs'] += 1
        if not same or changed or af.keys() != bf.keys():
            differences[uuid] = {'source_summary': a['summary']['programme'],
                'dev_summary': b['summary']['programme'], 'programme_matches': same,
                'changed': changed, 'source_only': [af[k] for k in af.keys() - bf.keys()],
                'dev_only': [bf[k] for k in bf.keys() - af.keys()]}
        else:
            counts['programme_and_register_match'] += 1
        counts['different_outcomes'] += len(changed)
        counts['source_only_register_rows'] += len(af.keys() - bf.keys())
        counts['dev_only_register_rows'] += len(bf.keys() - af.keys())
    return counts, differences


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--overlay', type=Path, action='append', default=[])
    args = parser.parse_args()
    source, dev = load(args.folder, 'production'), load(args.folder, 'development')
    for overlay in args.overlay:
        for env, rows in [('production', source), ('development', dev)]:
            rows.update(load(overlay, env))
    counts, differences = compare(source, dev)
    output = args.overlay[-1] if args.overlay else args.folder
    (output / 'differences.private.json').write_text(json.dumps(differences), encoding='utf-8')
    summary = {'coverage': {'production': len(source), 'development': len(dev)},
        'compared': len(source.keys() & dev.keys()), 'counts': dict(counts)}
    (output / 'comparison.json').write_text(json.dumps(summary), encoding='utf-8')
    print(json.dumps(summary))
