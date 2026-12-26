"""Guarded production-reference hours repair; preview unless explicitly applied.

Uses the established audited repair transaction. Never resurrects retired Dev
progress, changes assignments, creates modules, or modifies programme targets.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import apply_completed_hours_correction as repair
from restore_production_plan_coverage import plan_state


def eligible_pairs(pairs):
    return [(source, target) for source, target in pairs if not target['deleted_at']]


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rehearse', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    source, target = repair.connect('production'), repair.connect('development')
    try:
        protected = {row['id'] for row in target.execute(repair.PROTECTION)}
        owners = target.execute('SELECT id,uuid::text FROM ONLY "Learner".learners').fetchall()
        references = source.execute('SELECT uuid::text FROM ONLY "Learner".learners').fetchall()
        for rows in (owners, references):
            if any(not row['uuid'] for row in rows) or len({row['uuid'] for row in rows}) != len(rows):
                raise RuntimeError('Ambiguous learner identity')
        source_uuids = {row['uuid'] for row in references}
        scope = [row['uuid'] for row in owners if row['id'] not in protected and row['uuid'] in source_uuids]
        pairs, held, _ = repair.choose(repair.rows(source, owner_uuids=scope),
            repair.rows(target, development=True, owner_uuids=scope), protected,
            manual_reference=True, lifecycle_reference=True)
        selected = eligible_pairs(pairs)
        held['retired_development_progress_preserved'] += len(pairs) - len(selected)
        if selected:
            selected, extra, _ = repair.choose(
                repair.rows(source, ids=[p['id'] for p, _ in selected]),
                repair.rows(target, development=True, ids=[d['id'] for _, d in selected]),
                protected, manual_reference=True, lifecycle_reference=True)
            held.update(extra)
            selected = eligible_pairs(selected)
            excluded = repair.source_validation(target, selected)
            held['linked_source_review'] += len(excluded)
            selected = [(p, d) for p, d in selected if d['id'] not in excluded]
        report = {'candidate_records': len(selected),
            'learners': len({d['learner_id'] for _, d in selected}), 'held': dict(held),
            'delta_seconds': sum(repair.value(p) - repair.value(d) for p, d in selected),
            'changed_fields': {key: sum(p[key] != d[key] for p, d in selected) for key in repair.FIELDS},
            'database_write_committed': False}
        print(json.dumps(report), flush=True)
        if not selected or not (args.rehearse or args.apply):
            return
        fresh = repair.connect('production')
        try:
            current = {row['id']: row for row in repair.rows(fresh, ids=[p['id'] for p, _ in selected])}
            if any(current.get(p['id'], {}).get('fingerprint') != p['fingerprint'] for p, _ in selected):
                raise RuntimeError('Production changed; repeat preview')
        finally:
            fresh.rollback()
            fresh.close()
        original_preservation = repair.preserved_state

        def preserved(db, ids):
            return repair.digest([original_preservation(db, ids), plan_state(db, learner_ids=ids)])

        repair.preserved_state = preserved
        path, manifest = repair.private_manifest(selected, report)
        result = repair.apply_batch(selected, path, manifest, rehearse=args.rehearse)
        verify = repair.connect('development')
        try:
            actual = {str(row['id']): row['fingerprint'] for row in repair.rows(
                verify, development=True, ids=[d['id'] for _, d in selected])}
            expected = ({str(d['id']): d['fingerprint'] for _, d in selected}
                        if args.rehearse else result['after_fingerprints'])
            if actual != expected:
                raise RuntimeError('Independent readback differs; inspect private receipt')
            if preserved(verify, sorted({d['learner_id'] for _, d in selected})) != result['preserved_state']:
                raise RuntimeError('Independent plan/target preservation check differs')
        finally:
            verify.rollback()
            verify.close()
        report.update(database_write_committed=args.apply, rollback_rehearsal=args.rehearse,
                      verified_readback=True, preserved_plan_and_targets=True,
                      audit_revisions=result['audit_revisions'], receipt=path.parent.name)
        (path.parent / 'my-progress-summary.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report), flush=True)
    finally:
        source.rollback()
        source.close()
        target.rollback()
        target.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error_type': type(error).__name__,
                          'sqlstate': getattr(error, 'sqlstate', None)}))
        raise SystemExit(1)
