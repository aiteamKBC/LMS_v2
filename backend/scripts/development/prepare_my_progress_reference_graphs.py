"""Read-only exact reference graphs for an authorized, bounded learner scope.

Free Courses, assignments, finalized history and transfers retain existing
admission guards. This prepares reviewable data; it never writes a database.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import restore_merged_journal_graph as repair
from reconcile_my_progress_journal import admission
from restore_production_plan_coverage import secure_folder


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--owners', type=Path, required=True)
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.owners.resolve().is_relative_to(private):
        raise ValueError('Private owner manifest required')
    owners = json.loads(args.owners.read_text())
    uuids = [r['uuid'] for r in owners]
    if not 1 <= len(uuids) <= 20 or len(set(uuids)) != len(uuids):
        raise ValueError('Bounded unambiguous owner scope required')
    source, target = repair.connect('production'), repair.connect('development')
    try:
        context = {}
        pairs, held = repair.inspect(source, target, None, review_context=context,
            preserve_review_history=True, owner_uuids=uuids)
        if any(r['production']['id'] != r['development']['id'] for r in pairs):
            raise ValueError('Canonical identity remapping requires separate review')
        ids = [r['development']['id'] for r in pairs]
        a, b = repair.snapshot(source, 'production', ids), repair.snapshot(target, 'development', ids)
        by_id = {r['journal']['id']: r for r in a}
        rejected = set()
        for row in b:
            reference = by_id.get(row['journal']['id'])
            reason = admission(reference, row) if reference else 'missing_journal'
            if reason:
                rejected.add(row['progress']['id'])
                held[reason] += 1
        finalized = repair.finalized_journal_changes(target, a, b)
        rejected.update(finalized)
        held['finalized_journal_requires_review'] += len(finalized)
        eligible = {r['progress']['id'] for r in b} - rejected
        a = [r for r in a if r['progress']['id'] in eligible]
        b = [r for r in b if r['progress']['id'] in eligible]
        if {r['journal']['id'] for r in a} != {r['journal']['id'] for r in b}:
            raise ValueError('Reference graph identity sets differ')
        folder = secure_folder('my-progress-62-reviewed-graphs')
        (folder / 'owners.private.json').write_text(json.dumps([
            {'uuid': u, 'state': 'different'} for u in uuids]), encoding='utf-8')
        (folder / 'reviewed-reference.private.json').write_text(json.dumps(
            {'source': a, 'target': b}, default=str), encoding='utf-8')
        summary = {'owners_checked': len(uuids), 'eligible_progress': len(eligible),
            'eligible_journal_rows': len(b), 'affected_owners': len({r['uuid'] for r in b}),
            'held': dict(held), 'private_folder': folder.name, 'database_writes': False}
        (folder / 'summary.json').write_text(json.dumps(summary), encoding='utf-8')
        print(json.dumps(summary), flush=True)
    finally:
        source.close()
        target.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__, 'sqlstate': getattr(error, 'sqlstate', None)}))
        raise SystemExit(1)
