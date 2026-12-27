"""Remove a duplicate hour allocation after an exact native-attempt restoration.

Original submissions, acceptance, attempts, signatures and evidence are immutable.
Production remains read-only. Default invocation only prepares private proof.
"""
import argparse
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import traceback

from restore_my_progress_retired_evidence import (
    connect, dev_writer, fetch, verify, preservation, secure_folder, PROTECTED_TABLES,
    lock_journal_scopes, native_free_or_attendance,
)
from reviewed_journal_scopes import valid_month


def read_proof(db, item, development):
    side = item['development' if development else 'production']
    native_id = side['native']['id']
    submission_id = side['submission']['id']
    owner_field = 'id' if development else 'enrolment_id'
    row = db.execute(f'''SELECT l.uuid::text,to_jsonb(s) submission,to_jsonb(p) native
        FROM "Learner".learning_reflection_submissions s
        JOIN ONLY "Learner".learners l ON l.{owner_field}::text=s.learner_id::text
        JOIN "Learner".learner_progress_entries p ON p.learner_id=l.id AND p.id=%s
        WHERE s.id::text=%s AND l.uuid::text=%s''', [native_id, submission_id, item['uuid']]).fetchone()
    if row is None:
        raise ValueError('Unverified owner or original attempt')
    generated = db.execute('''SELECT to_jsonb(p) record FROM "Learner".learner_progress_entries p
        WHERE p.learner_id=%s AND p.source_system='reflection_submission' AND p.source_activity_id=%s''',
        [row['native']['learner_id'], submission_id]).fetchall()
    row['generated'] = [r['record'] for r in generated]
    return row


def admissible(a, b):
    if a['uuid'] != b['uuid'] or a['generated'] or len(b['generated']) != 1:
        return False
    sa, sb, na, nb = a['submission'], b['submission'], a['native'], b['native']
    generated = b['generated'][0]
    if (sa['activity_type'] not in ('quiz', 'reading') or sa['activity_type'] != sb['activity_type']
            or sa['id'] != sb['id'] or sa['status'] != 'accepted' or sb['status'] != 'accepted'
            or sa.get('progress_entry_id') or sb.get('progress_entry_id') != generated['id']
            or generated.get('source_activity_id') != sb['id'] or generated['kind'] != 'reflection'
            or generated.get('source_system') != 'reflection_submission'
            or generated.get('deleted_at') or generated.get('accepted') is not True
            or not isinstance(generated.get('actual_seconds'), int) or generated['actual_seconds'] <= 0
            or generated.get('actual_basis') != 'reflection:coach_review'):
        return False
    fields = ('kind', 'component_ref', 'quiz_ref', 'submitted_at', 'started_at', 'declared_completed_at',
              'claimed_seconds', 'verified_seconds', 'reported_time', 'time_tracking_source', 'actual_seconds',
              'time_tracking_session_ref', 'passed')
    if any(na.get(k) != nb.get(k) for k in fields):
        return False
    if any(p.get('source_system') or p.get('deleted_at') or p.get('accepted') is not True
           or p.get('free_course_ref') or p.get('free_component_ref') for p in (na, nb)):
        return False
    if generated.get('free_course_ref') or generated.get('free_component_ref'):
        return False
    if any(p.get('component_type') == 'assignment' for p in (na, nb, generated)):
        return False
    for native in (na, nb):
        if native.get('actual_seconds') is None:
            if native.get('component_link_source') not in ('direct', 'quiz_ref'):
                return False
        elif not isinstance(native['actual_seconds'], (int, float)) or native['actual_seconds'] <= 0:
            return False
    for submission, native in ((sa, na), (sb, nb)):
        receipt = submission.get('full_submission') or {}
        if receipt.get('reflectionTimeEdited') is not False:
            return False
        if submission['activity_type'] == 'quiz':
            quiz = str(submission.get('quiz_id') or '')
            if not quiz and str(submission.get('activity_id', '')).startswith('quiz-'):
                quiz = str(submission['activity_id'])[5:]
            if not quiz or quiz != str(native.get('quiz_ref')) or native['kind'] != 'quiz':
                return False
        elif not submission.get('component_ref') or submission['component_ref'] != native.get('component_ref'):
            return False
        try:
            instant = lambda v: datetime.fromisoformat(v.replace('Z', '+00:00'))
            distance = abs((instant(submission['submitted_at']) - instant(native['submitted_at'])).total_seconds())
        except (TypeError, ValueError, AttributeError):
            return False
        if distance >= 1:
            return False
    verified = na.get('verified_seconds')
    return (sa['submitted_at'] == sb['submitted_at'] and sa['actual_time_hours'] == sb['actual_time_hours']
            and isinstance(verified, (int, float)) and verified > 0)


def protections(db, graphs):
    if native_free_or_attendance(db, list(graphs)):
        raise ValueError('Free, attendance or subject-attempt evidence')
    for graph in graphs.values():
        p = graph['progress']
        if not valid_month(p.get('reporting_month')):
            raise ValueError('Unknown allocation month')
        if graph['sources'] or graph['journal'] or graph['segments']:
            raise ValueError('Linked historical allocation')
        row = db.execute('''SELECT EXISTS(SELECT 1 FROM "Learner".progress_transfer_requests t
            JOIN ONLY "Learner".learners l ON l.id=%s WHERE t.learner_id=l.id OR t.enrolment_id=l.enrolment_id) transfer,
            (SELECT event_type FROM "Learner".manual_month_finalization_events
             WHERE learner_id=%s AND report_month=%s ORDER BY id DESC LIMIT 1) finalization''',
            [p['learner_id'], p['learner_id'], p['reporting_month']]).fetchone()
        if row['transfer'] or row['finalization'] == 'finalized':
            raise ValueError('Protected current allocation')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--lock-wait-seconds', type=int, default=5)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--rehearse', action='store_true')
    modes.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.lock_wait_seconds <= 55:
        raise ValueError('Lock wait must be between 1 and 55 seconds')
    private = Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups'
    if not args.plan.resolve().is_relative_to(private.resolve()):
        raise ValueError('Restricted plan required')
    plan = json.loads(args.plan.read_text())
    if not 1 <= len(plan) <= 2:
        raise ValueError('Bounded reviewed scope required')
    source, target = connect('production'), connect('development')
    try:
        proof = [(read_proof(source, item, False), read_proof(target, item, True)) for item in plan]
        if not all(admissible(a, b) for a, b in proof):
            raise ValueError('Unverified duplicate allocation')
        ids = [b['generated'][0]['id'] for _, b in proof]
        graphs = fetch(target, ids)
        protections(target, graphs)
    finally:
        source.close(); target.close()
    if not (args.apply or args.rehearse):
        print(json.dumps({'eligible': len(ids), 'database_writes': False}))
        return
    folder = secure_folder('my-progress-reflection-hour-aliases')
    (folder / 'preimages.private.json').write_text(json.dumps({'proof': proof, 'graphs': graphs}))
    expected = deepcopy(graphs)
    for graph in expected.values():
        graph['progress'].update(actual_seconds=0, actual_basis='production-reference:already-counted-native-attempt')
    writer = dev_writer()
    try:
        writer.execute("SELECT set_config('lock_timeout',%s,true)", [f'{args.lock_wait_seconds}s'])
        lock_journal_scopes(writer, sorted({(g['progress']['learner_id'], g['progress']['reporting_month']) for g in graphs.values()}))
        owners = sorted({g['progress']['learner_id'] for g in graphs.values()})
        writer.execute('SELECT id FROM ONLY "Learner".learners WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [owners]).fetchall()
        writer.execute('LOCK TABLE ' + ','.join(PROTECTED_TABLES + ('"Learner".learning_reflection_submissions',
                       '"Learner".learner_activity_documents', '"Learner".learner_journal_rows')) + ' IN SHARE ROW EXCLUSIVE MODE')
        if fetch(writer, ids) != graphs or any(read_proof(writer, item, True) != b for item, (_, b) in zip(plan, proof)):
            raise ValueError('Concurrent evidence change')
        protections(writer, graphs)
        kept = preservation(writer, graphs)
        writer.execute("SELECT set_config('lms.activity_revision_actor',%s,true)", [folder.name])
        updated = writer.execute('''UPDATE "Learner".learner_progress_entries SET actual_seconds=0,
            actual_basis='production-reference:already-counted-native-attempt' WHERE id=ANY(%s)''', [ids])
        if updated.rowcount != len(ids):
            raise ValueError('Unexpected update scope')
        after = fetch(writer, ids)
        verify(after, expected)
        if preservation(writer, graphs) != kept:
            raise ValueError('Native attempts, submissions, signatures or other evidence changed')
        audited = {r['progress_id'] for r in writer.execute('SELECT DISTINCT progress_id FROM "Learner".learner_activity_revisions WHERE actor=%s', [folder.name])}
        if audited != set(ids):
            raise ValueError('Audit coverage incomplete')
        (folder / 'validated.private.json').write_text(json.dumps(after))
        writer.commit() if args.apply else writer.rollback()
    except BaseException:
        writer.rollback()
        raise
    finally:
        writer.close()
    fresh = connect('development')
    try:
        if fetch(fresh, ids) != (after if args.apply else graphs) or preservation(fresh, graphs) != kept:
            raise ValueError('Independent readback failed')
    finally:
        fresh.close()
    report = {'records': len(ids), 'applied': args.apply, 'rollback_rehearsal': args.rehearse,
              'independently_verified': True, 'private_folder': str(folder)}
    (folder / 'receipt.json').write_text(json.dumps(report))
    print(json.dumps(report))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__, 'sqlstate': getattr(error, 'sqlstate', None),
                          'frames': [{'file': Path(f.filename).name, 'line': f.lineno}
                                     for f in traceback.extract_tb(error.__traceback__)[-4:]]}))
        raise SystemExit(1)
