"""Existing journal graph restoration with the My Progress scope guards.

Only identical reviewed histories are admitted. No deleted evidence is revived,
no assignment graph is changed, and Dev plans/targets are preserved. The existing
repair supplies private preimages, normal audit triggers and independent readback.
"""
from pathlib import Path
import argparse
import json
import os
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import restore_merged_journal_graph as repair
from restore_production_plan_coverage import plan_state

original_admission = repair.admission
original_preserved = repair.preserved
reviewed_graphs = None


def admission(source, target, **kwargs):
    if reviewed_graphs is not None:
        key = target['journal']['id']
        expected = reviewed_graphs.get(key)
        if expected is None or source != expected[0] or target != expected[1]:
            return 'outside_exact_reviewed_reference'
    for name in ('journal', 'progress', 'source'):
        if target[name].get('deleted_at'):
            return 'retired_development_evidence_preserved'
        for row in (source[name], target[name]):
            if any('assignment' in str(row.get(key) or '').lower()
                   for key in ('kind', 'category', 'component_type', 'activity_type')):
                return 'assignment_owned_by_other_session'
    return original_admission(source, target, **kwargs)


def preserved(db, owners, selected):
    return repair.digest([original_preserved(db, owners, selected), plan_state(db, learner_ids=owners)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--reviewed-reference-inventory', type=Path)
    extra, rest = parser.parse_known_args()
    sys.argv = [sys.argv[0], *rest]
    if any(flag in sys.argv for flag in ('--production-values-preserve-history', '--recorded-retirements')):
        raise SystemExit('Only identical reviewed histories are permitted')
    if extra.reviewed_reference_inventory:
        private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
        if not extra.reviewed_reference_inventory.resolve().is_relative_to(private):
            raise SystemExit('Restricted reviewed inventory required')
        reviewed = json.loads(extra.reviewed_reference_inventory.read_text())
        source = {r['journal']['id']: r for r in reviewed['source']}
        target = {r['journal']['id']: r for r in reviewed['target']}
        if not source or source.keys() != target.keys():
            raise SystemExit('Incomplete reviewed graph')
        reviewed_graphs = {key: (source[key], target[key]) for key in source}
        sys.argv.append('--production-values-preserve-history')
    elif '--matching-closed-reference' not in sys.argv:
        sys.argv.append('--matching-closed-reference')
    repair.admission = admission
    repair.preserved = preserved
    try:
        repair.main()
    except Exception as error:
        import json
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__,
                          'sqlstate': getattr(error, 'sqlstate', None)}))
        raise SystemExit(1)
