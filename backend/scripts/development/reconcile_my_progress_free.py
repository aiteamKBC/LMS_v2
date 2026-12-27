"""Match existing owned Free Course progress to verified production evidence.

No new assignments, components or progress rows. Retired Dev evidence is never
reactivated. Private preimages, rollback rehearsal and readback are mandatory
operator evidence; production connections are always read-only.
"""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import apply_completed_hours_correction as recovery
from restore_production_plan_coverage import plan_state, secure_folder
from psycopg.types.json import Jsonb

TABLE = '"Learner".learner_free_course_progress'


def desired(pair):
    source, target = pair['source'], pair['target']
    if not target or source['uuid'] != target['uuid']:
        raise ValueError('Verified existing owner required')
    a, b = source['record'], target['record']
    if any(a[k] != b[k] for k in ('component_ref', 'free_course_ref')):
        raise ValueError('Activity ownership differs')
    if b['deleted_at'] or b['status'] != 'active':
        raise ValueError('Retired development evidence is preserved')
    if a['status'] not in ('active', 'inactive'):
        raise ValueError('Unknown source lifecycle')
    fields = {k: a[k] for k in ('completed_at', 'status', 'deleted_at')}
    # Production's original active-row model represents completion. Inactive
    # rows retain the existing descriptive state; lifecycle excludes them.
    if a['status'] == 'active' and not a['deleted_at']:
        fields.update(is_completed=True, activity_state='completed')
    return {**b, **fields}


def snapshot(db, ids):
    return {r['record']['id']: r for r in db.execute('''SELECT l.uuid::text,to_jsonb(f) record
        FROM "Learner".learner_free_course_progress f
        JOIN ONLY "Learner".learners l ON l.id=f.learner_id WHERE f.id=ANY(%s)''', [ids])}


def definitions(db, refs):
    return {r['id']: r for r in db.execute('''SELECT id,type,expected_otjh::text,title,description,
        settings_json::jsonb->'quizId' quiz,
        settings_json::jsonb->'readingContent' reading,
        settings_json::jsonb->'resourceUrl' resource,
        settings_json::jsonb->'videoUrl' video,
        settings_json::jsonb->'audioUrl' audio,
        settings_json::jsonb->'uploadedFileUrl' uploaded
        FROM curriculum.free_programme_components WHERE id=ANY(%s)''', [refs])}


def parents(db, pairs):
    ids = [r['target']['record']['id'] for r in pairs]
    return db.execute('''SELECT f.id,to_jsonb(c) component,to_jsonb(w) week,to_jsonb(course) course,
        EXISTS(SELECT 1 FROM "Learner".learner_free_courses a WHERE a.learner_id=f.learner_id
               AND a.free_course_ref=f.free_course_ref) assigned,
        EXISTS(SELECT 1 FROM "Learner".learner_free_course_historical_activities h
               JOIN "Learner".learner_free_courses a ON a.id=h.assignment_id
               WHERE a.learner_id=f.learner_id AND h.existing_free_component_ref=f.component_ref) historical
        FROM "Learner".learner_free_course_progress f
        LEFT JOIN curriculum.free_programme_components c ON c.id=f.component_ref
        LEFT JOIN curriculum.free_course_weeks w ON w.id=c.free_module_id
        LEFT JOIN curriculum.free_courses course ON course.id=w.course_id AND course.id=f.free_course_ref
        WHERE f.id=ANY(%s) ORDER BY f.id''', [ids]).fetchall()


def check_parents(rows, expected_count):
    from audit_my_progress_native_inputs import inactive
    if len(rows) != expected_count:
        raise ValueError('Incomplete parent evidence')
    for row in rows:
        if not row['assigned'] or row['historical']:
            raise ValueError('Unassigned or immutable historical activity')
        if any(not row[k] or inactive(row[k]) for k in ('component', 'week', 'course')):
            raise ValueError('Missing or retired Free Course parent')


def preserved(db, ids):
    assignments = db.execute('''SELECT id,md5(to_jsonb(a)::text) hash
        FROM "Learner".learner_free_courses a WHERE learner_id=ANY(%s) ORDER BY id''', [ids]).fetchall()
    return recovery.digest([recovery.preserved_state(db, ids),
                            plan_state(db, learner_ids=ids), assignments])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--inventory', type=Path, required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--rehearse', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = ap.parse_args()
    root = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.inventory.resolve().is_relative_to(root):
        raise ValueError('Protected inventory required')
    pairs = [r for r in json.loads(args.inventory.read_text(encoding='utf-8')) if r['reason'] == 'candidate']
    expected = {r['target']['record']['id']: {'uuid': r['source']['uuid'], 'record': desired(r)} for r in pairs}
    source_expected = {r['source']['record']['id']: r['source'] for r in pairs}
    before = {r['target']['record']['id']: r['target'] for r in pairs}
    if len(expected) != len(pairs) or len(source_expected) != len(pairs):
        raise ValueError('Duplicate input identity')
    owner_ids = sorted({r['target']['record']['learner_id'] for r in pairs})
    refs = list({r['source']['record']['component_ref'] for r in pairs})
    p, d = recovery.connect('production'), recovery.connect('development')
    try:
        if snapshot(p, list(source_expected)) != source_expected or snapshot(d, list(before)) != before:
            raise RuntimeError('Inventory drift; recapture before writing')
        parent_rows = parents(d, pairs)
        check_parents(parent_rows, len(pairs))
        content = definitions(p, refs)
        if set(content) != set(refs) or definitions(d, refs) != content:
            raise RuntimeError('Activity definition or awarded duration differs')
        print(json.dumps({'verified_existing_records': len(pairs), 'learners': len(owner_ids),
                          'new_assignments': 0, 'new_modules': 0}), flush=True)
        if not pairs or not (args.rehearse or args.apply):
            return
        folder = secure_folder('my-progress-free-repair')
        (folder / 'preimages.private.json').write_text(json.dumps(pairs), encoding='utf-8')
        writer = recovery.dev_writer()
        try:
            writer.execute('LOCK TABLE ' + TABLE + ' IN SHARE ROW EXCLUSIVE MODE')
            writer.execute('''LOCK TABLE "Learner".learner_free_courses,
                "Learner".learner_free_course_historical_activities,curriculum.free_programme_components,
                curriculum.free_course_weeks,curriculum.free_courses IN SHARE MODE''')
            if (snapshot(writer, list(before)) != before or parents(writer, pairs) != parent_rows
                    or definitions(writer, refs) != content):
                raise RuntimeError('Destination or parent changed')
            guard = preserved(writer, owner_ids)
            others_before = writer.execute('''SELECT id,md5(to_jsonb(f)::text) hash FROM
                "Learner".learner_free_course_progress f WHERE learner_id=ANY(%s)
                AND NOT(id=ANY(%s)) ORDER BY id''', [owner_ids, list(before)]).fetchall()
            for key, value in expected.items():
                r = value['record']
                changed = writer.execute('''UPDATE "Learner".learner_free_course_progress f
                    SET completed_at=%s,status=%s,deleted_at=%s,is_completed=%s,activity_state=%s
                    WHERE id=%s AND to_jsonb(f)=%s RETURNING id''',
                    [r['completed_at'], r['status'], r['deleted_at'], r['is_completed'],
                     r['activity_state'], key, Jsonb(before[key]['record'])]).fetchall()
                if len(changed) != 1:
                    raise RuntimeError('Conditional update failed')
            if snapshot(writer, list(expected)) != expected or preserved(writer, owner_ids) != guard:
                raise RuntimeError('Result or plan preservation differs')
            others_after = writer.execute('''SELECT id,md5(to_jsonb(f)::text) hash FROM
                "Learner".learner_free_course_progress f WHERE learner_id=ANY(%s)
                AND NOT(id=ANY(%s)) ORDER BY id''', [owner_ids, list(before)]).fetchall()
            if others_before != others_after:
                raise RuntimeError('Unrelated Free Course progress changed')
            fresh = recovery.connect('production')
            try:
                if snapshot(fresh, list(source_expected)) != source_expected or definitions(fresh, refs) != content:
                    raise RuntimeError('Production changed before commit')
            finally:
                fresh.close()
            receipt = {'expected': expected, 'preserved': guard, 'owners': owner_ids}
            (folder / 'validated.private.json').write_text(json.dumps(receipt), encoding='utf-8')
            if args.apply:
                writer.commit()
            else:
                writer.rollback()
        except BaseException:
            writer.rollback()
            raise
        finally:
            writer.close()
        verify = recovery.connect('development')
        try:
            if snapshot(verify, list(expected)) != (expected if args.apply else before):
                raise RuntimeError('Independent readback differs')
            if preserved(verify, owner_ids) != guard:
                raise RuntimeError('Independent plan preservation differs')
        finally:
            verify.close()
        report = {'status': 'COMMITTED_AND_VERIFIED' if args.apply else 'REHEARSAL_ROLLED_BACK',
                  'records': len(pairs), 'learners': len(owner_ids), 'planned_hours_preserved': True,
                  'unrelated_progress_preserved': True, 'private_receipt': folder.name}
        (folder / ('committed.private.json' if args.apply else 'rehearsed.private.json')).write_text(
            json.dumps(receipt), encoding='utf-8')
        (folder / 'summary.json').write_text(json.dumps(report), encoding='utf-8')
        print(json.dumps(report), flush=True)
    finally:
        p.close()
        d.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        import traceback
        print(json.dumps({'status': 'blocked', 'error_type': type(error).__name__,
            'sqlstate': getattr(error, 'sqlstate', None), 'frames': [
                {'file': Path(f.filename).name, 'line': f.lineno}
                for f in traceback.extract_tb(error.__traceback__)[-4:]]}))
        raise SystemExit(1)
