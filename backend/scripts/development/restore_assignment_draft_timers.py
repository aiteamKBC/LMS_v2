"""Restore strictly monotonic draft autosave timers, after a rollback rehearsal."""
import argparse
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import rehearse_accepted_assignments as base
from rehearse_merged_assignments import all_submission_hashes
from restore_shared_assignment_records import protected, normalize
from restore_assignment_week_links import guard_owners
from psycopg.types.json import Jsonb

ARCHITECTURE = {'learner_id', 'legacy_enrolment_id', 'enrolment_id', 'learner_name',
                'programme_name', 'plan_component_id', 'monthly_target_id', 'progress_entry_id'}


def verified_target(source, target, *, authored_week_title=None):
    if source['uuid'] != target['uuid']:
        raise ValueError('Canonical owner mismatch')
    a, b = source['row'], target['row']
    if a['id'] != b['id'] or a['status'] != 'draft' or b['status'] != 'draft':
        raise ValueError('Only the same draft identity is eligible')
    if any(row.get(k) for row in (a, b) for k in ('progress_entry_id', 'reviewed_at', 'reviewed_by')):
        raise ValueError('Reviewed or linked work is excluded')
    if a.get('activity_type') != 'assignment' or b.get('activity_type') != 'assignment':
        raise ValueError('Assignment required')
    changed = {k for k in a.keys() & b.keys() - ARCHITECTURE if a[k] != b[k]}
    if not {'full_submission', 'submitted_at'} <= changed or not changed <= {'full_submission', 'submitted_at', 'week_title'}:
        raise ValueError('Changes extend beyond draft autosave metadata')
    left, right = deepcopy(a['full_submission']), deepcopy(b['full_submission'])
    if not isinstance(left, dict) or not isinstance(right, dict):
        raise ValueError('Structured draft required')
    new, old = left.pop('assignmentElapsedSeconds', None), right.pop('assignmentElapsedSeconds', None)
    if isinstance(left.get('monthlyAssignment'), dict) and isinstance(right.get('monthlyAssignment'), dict):
        # Wizard position is autosave metadata; all actual answers must still match.
        left['monthlyAssignment'].pop('step', None)
        right['monthlyAssignment'].pop('step', None)
    if 'week_title' in changed:
        if authored_week_title is None or a['week_title'] != authored_week_title or left.get('weekTitle') != authored_week_title:
            raise ValueError('Source week label is not the canonical authored label')
        left.pop('weekTitle', None)
        right.pop('weekTitle', None)
    if type(new) is not int or type(old) is not int or not 0 <= old < new or left != right:
        raise ValueError('Timer is not monotonic or learner content differs')
    if datetime.fromisoformat(a['submitted_at']) <= datetime.fromisoformat(b['submitted_at']):
        raise ValueError('Source save is not newer')
    result = {**b, 'full_submission': a['full_submission'], 'submitted_at': a['submitted_at']}
    if 'week_title' in changed:
        result['week_title'] = a['week_title']
    return result


def preservation(db, owners, ids):
    result = protected(db, owners, submission_ids=ids)
    result['other_submissions'] = all_submission_hashes(db, ids)
    for name in ('shared_reward_outbox', 'shared_reward_saved_progress'):
        result[name] = db.execute('SELECT count(*) n,md5(string_agg(h,\'\' ORDER BY h)) h FROM '
            '(SELECT md5(to_jsonb(t)::text) h FROM "Engagement".' + name + ' t) x').fetchone()
    result['reward_queue_identities'] = db.execute('''SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) h
        FROM (SELECT md5(jsonb_build_array(progress_id,session_id,created_at)::text) h
              FROM "Engagement".shared_reward_outbox) x''').fetchone()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    p = base.connect('production')
    w = base.dev_writer()
    committed = False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:
            raise RuntimeError('Another recovery owns the Dev lock')
        candidates = json.loads((folder / 'learners.private.json').read_text())
        ids = [d['id'] for row in candidates for d in row['differences'] if d['category'] == 'different_fields']
        source, target = base.read_submissions(p, ids, True), base.read_submissions(w, ids)
        selected = []
        for sid in ids:
            try:
                title = w.execute('''SELECT w.title FROM curriculum.components c JOIN curriculum.weeks w
                    ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id WHERE c.id=%s''',
                    [source[sid]['row']['component_ref']]).fetchone()
                after = verified_target(source[sid], target[sid], authored_week_title=title['title'] if title else None)
            except (ValueError, KeyError):
                continue
            owner = w.execute('''SELECT l.id,l.uuid::text,u.uuid::text account_uuid FROM ONLY "Learner".learners l
                JOIN enrolment."Created_users" u ON u.id=l.enrolment_id WHERE l.id=%s''', [after['learner_id']]).fetchone()
            if not owner or owner['uuid'] != source[sid]['uuid'] or owner['account_uuid'] != owner['uuid']:
                raise RuntimeError('Canonical account identity mismatch')
            plans = base.owned_plan(w, owner['id'], after['component_ref'])
            if len(plans) != 1 or after.get('plan_component_id') != plans[0]['plan_component_id']:
                raise RuntimeError('Canonical assignment ownership is not unique')
            selected.append({'id': sid, 'source': source[sid], 'before': target[sid], 'after': after})
        if not selected:
            raise RuntimeError('No verified timer-only repairs')
        digest = base.digest(selected)
        if args.apply:
            receipt = json.loads((folder / 'timer-rehearsal.json').read_text())
            if receipt.get('status') != 'PASS' or not receipt.get('rollback_verified') or receipt.get('digest') != digest:
                raise RuntimeError('Exact successful rehearsal required')
        ids = [r['id'] for r in selected]
        w.execute('LOCK TABLE ' + base.SUBMISSIONS + ' IN SHARE ROW EXCLUSIVE MODE')
        # Freeze worker bookkeeping while checking exact transactional effects.
        # Never disable triggers or suppress actual queue mutations from this repair.
        w.execute('LOCK TABLE "Engagement".shared_reward_outbox,"Engagement".shared_reward_saved_progress IN SHARE ROW EXCLUSIVE MODE')
        if base.read_submissions(w, ids) != {r['id']: r['before'] for r in selected}:
            raise RuntimeError('Target drift before lock')
        owners = guard_owners(w, folder, [r['after']['learner_id'] for r in selected])
        before = preservation(w, owners, ids)
        print(json.dumps({'stage': 'protected_baseline', 'candidates': len(ids)}), flush=True)
        base.save(folder, 'timer-manifest.private.json', selected)
        base.save(folder, 'timer-protected-before.private.json', before)
        for row in selected:
            w.execute('UPDATE ' + base.SUBMISSIONS + ' SET full_submission=%s,submitted_at=%s,week_title=%s WHERE id=%s',
                      [Jsonb(row['after']['full_submission']), row['after']['submitted_at'], row['after']['week_title'], row['id']])
            w.execute('''INSERT INTO "Learner".learner_activity_revisions
                (learner_id,progress_id,report_month,source_system,source_ref,change_kind,before_snapshot,after_snapshot,actor,changed_at)
                VALUES (%s,NULL,NULL,'assignment_parity_restore',%s,'draft_timer_restored',%s,%s,%s,clock_timestamp())''',
                [row['after']['learner_id'], row['id'], Jsonb(row['before']['row']), Jsonb(row['after']), folder.name])
        actual = base.read_submissions(w, ids)
        if {k: v['row'] for k, v in actual.items()} != {r['id']: r['after'] for r in selected}:
            raise RuntimeError('Unexpected submission trigger effect')
        after_protected = preservation(w, owners, ids)
        base.save(folder, 'timer-protected-after.private.json', after_protected)
        if after_protected != before:
            raise RuntimeError('Protected data changed')
        print(json.dumps({'stage': 'exact_transaction_preservation_verified'}), flush=True)
        p.rollback()
        p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if base.read_submissions(p, ids, True) != {r['id']: r['source'] for r in selected}:
            raise RuntimeError('Source changed during verification')
        if args.apply:
            w.commit()
            committed = True
        else:
            w.rollback()
        w.close()
        w = None
        verify = base.connect('development')
        try:
            expected = actual if args.apply else {r['id']: r['before'] for r in selected}
            independent = preservation(verify, owners, ids)
            # The worker may retry existing jobs after the transaction releases its
            # lock. Exact queue-state equality was already required while locked;
            # independently retain queue identities and all saved reward records.
            business_before = {k: v for k, v in before.items() if k != 'shared_reward_outbox'}
            business_after = {k: v for k, v in independent.items() if k != 'shared_reward_outbox'}
            base.save(folder, 'timer-independent-protection.private.json', independent)
            if base.read_submissions(verify, ids) != expected or business_after != business_before:
                raise RuntimeError('Independent readback or preservation failed')
        finally:
            verify.close()
        receipt = {'status': 'PASS', 'digest': digest, 'submissions': len(ids), 'committed': committed,
                   'rollback_verified': not args.apply, 'protected_data_unchanged': True,
                   'progress_ksb_evidence_writes': 0, 'production_read_only': True}
        base.save(folder, 'timer-commit.json' if args.apply else 'timer-rehearsal.json', receipt)
        print(json.dumps(receipt), flush=True)
    except Exception as exc:
        base.save(folder, 'timer-error.private.json', {'error': type(exc).__name__, 'detail': str(exc), 'committed': committed})
        raise
    finally:
        if w is not None:
            w.rollback()
            w.close()
        p.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'status': 'BLOCKED', 'error': type(exc).__name__}))
        raise SystemExit(1)
