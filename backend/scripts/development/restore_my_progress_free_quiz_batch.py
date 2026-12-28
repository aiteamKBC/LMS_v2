"""Bounded owner batches of the verified zero-hour Free quiz history repair."""
import argparse
import json
import os
from pathlib import Path

from psycopg.types.json import Jsonb
from restore_my_progress_free_quiz import (
    admission, attempt_values, connect, dev_writer, preserved, target,
    secure_folder, snapshot, quiz_definitions, quiz_graph, question_definitions,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.manifest.resolve().is_relative_to(private):
        raise ValueError('Private manifest required')
    rows = json.loads(args.manifest.read_text())
    if not 1 <= len(rows) <= 25 or len({r['uuid'] for r in rows}) != 1:
        raise ValueError('Use at most 25 activities for one owner')
    ids = [r['source_progress'] for r in rows]
    components = [r['free_component'] for r in rows]
    if len(set(ids)) != len(ids) or len(set(components)) != len(components):
        raise ValueError('Repeated source or target identity')
    p, d = connect('production'), connect('development')
    try:
        originals = snapshot(p, ids)
        targets = {r['free_component']: target(d, r) for r in rows}
        if set(originals) != set(ids):
            raise ValueError('Missing source attempt')
        for row in rows:
            original, component = originals[row['source_progress']], targets[row['free_component']]
            if original['uuid'] != row['uuid'] or admission(original['record'], component):
                raise ValueError('Source/target admission failed')
        mappings = {r['id']: r['quiz_id'] for r in p.execute('''SELECT c.id,
            coalesce((SELECT q.quiz_id::text FROM curriculum.quiz_component_links q WHERE q.component_id=c.id ORDER BY q.id LIMIT 1),
            c.settings_json->>'linkedQuizId') quiz_id FROM curriculum.components c
            WHERE c.id=ANY(%s) AND c.deleted_at IS NULL AND c.type='quiz' ''', [[r['source_component'] for r in rows]])}
        if any(mappings.get(r['source_component']) != targets[r['free_component']]['quiz_id'] for r in rows):
            raise ValueError('Original component/quiz mapping differs')
        refs = sorted({r['quiz_id'] for r in targets.values()})
        definitions, graph = quiz_definitions(p, refs), quiz_graph(p, ids)
        questions = question_definitions(p, graph)
        if len(definitions) != len(refs) or definitions != quiz_definitions(d, refs) or questions != question_definitions(d, graph):
            raise ValueError('Changed quiz or question definitions')
        folder = secure_folder('my-progress-free-native-quiz-batch')
        (folder / 'preimages.private.json').write_text(json.dumps({'manifest': rows, 'source': originals,
            'targets': targets, 'definitions': definitions, 'graph': graph}, default=str), encoding='utf-8')
        w = dev_writer()
        try:
            w.execute('''LOCK TABLE "Learner".subject_activity_attempts,"Learner".learner_free_course_progress,
                "Learner".learner_free_courses,"Learner".learner_free_course_historical_activities IN SHARE ROW EXCLUSIVE MODE''')
            w.execute('LOCK TABLE curriculum.quizzes,curriculum.quiz_questions,curriculum.free_programme_components,curriculum.free_course_weeks,curriculum.free_courses IN SHARE MODE')
            owner = w.execute('SELECT id FROM ONLY "Learner".learners WHERE uuid::text=%s FOR UPDATE', [rows[0]['uuid']]).fetchone()['id']
            if {r['free_component']: target(w, r) for r in rows} != targets or quiz_definitions(w, refs) != definitions or question_definitions(w, graph) != questions:
                raise ValueError('Target definition drift')
            assignments = w.execute('SELECT id,free_course_ref FROM "Learner".learner_free_courses WHERE learner_id=%s AND free_course_ref=ANY(%s)',
                                    [owner, sorted({r['course_id'] for r in targets.values()})]).fetchall()
            courses = {r['course_id'] for r in targets.values()}
            if len(assignments) != len(courses) or {r['free_course_ref'] for r in assignments} != courses:
                raise ValueError('Current course ownership is not unique')
            for table, field in (('subject_activity_attempts', 'free_component_ref'), ('learner_free_course_progress', 'component_ref')):
                if w.execute('SELECT 1 FROM "Learner".' + table + ' WHERE learner_id=%s AND ' + field + '=ANY(%s) LIMIT 1', [owner, components]).fetchone():
                    raise ValueError('Existing history must not be overwritten')
            if w.execute('SELECT 1 FROM "Learner".learner_free_course_historical_activities WHERE assignment_id=ANY(%s) AND existing_free_component_ref=ANY(%s)',
                         [[r['id'] for r in assignments], components]).fetchone():
                raise ValueError('Historical-only membership is immutable')
            guard = preserved(w, owner)
            attempts = [attempt_values(originals[r['source_progress']], targets[r['free_component']], graph, owner, folder.name) for r in rows]
            progress = [{'learner_id': owner, 'component_ref': r['free_component'],
                'free_course_ref': targets[r['free_component']]['course_id'],
                'completed_at': originals[r['source_progress']]['record']['submitted_at'],
                'status': 'active', 'is_completed': True, 'activity_state': 'completed'} for r in rows]

            def insert(table, values):
                columns = ','.join('"'+key+'"' for key in values[0])
                return [r['row'] for r in w.execute('INSERT INTO "Learner".' + table + ' (' + columns + ') SELECT ' + columns
                    + ' FROM jsonb_populate_recordset(NULL::"Learner".' + table + ',%s) RETURNING to_jsonb(' + table + ') row', [Jsonb(values)])]

            saved_attempts = insert('subject_activity_attempts', attempts)
            saved_progress = insert('learner_free_course_progress', progress)
            attempt_ids = [r['id'] for r in saved_attempts]
            progress_ids = [r['id'] for r in saved_progress]
            if len(saved_attempts) != len(rows) or len(saved_progress) != len(rows):
                raise ValueError('Inserted cardinality differs')
            for table, intended, actual in (
                ('subject_activity_attempts', attempts, saved_attempts),
                ('learner_free_course_progress', progress, saved_progress),
            ):
                columns = ','.join('"'+key+'"' for key in intended[0])
                expected = [r['row'] for r in w.execute('SELECT to_jsonb(v) row FROM (SELECT ' + columns
                    + ' FROM jsonb_populate_recordset(NULL::"Learner".' + table + ',%s)) v', [Jsonb(intended)])]
                key = 'free_component_ref' if table == 'subject_activity_attempts' else 'component_ref'
                actual_by_key = {r[key]: r for r in actual}
                if any({k: actual_by_key[r[key]][k] for k in r} != r for r in expected):
                    raise ValueError('Inserted fields differ from original evidence')
            if preserved(w, owner, attempt_ids, progress_ids) != guard:
                raise ValueError('Existing programme or Free history changed')
            fresh = connect('production')
            try:
                if snapshot(fresh, ids) != originals or quiz_graph(fresh, ids) != graph or quiz_definitions(fresh, refs) != definitions or question_definitions(fresh, graph) != questions:
                    raise ValueError('Production drift')
            finally:
                fresh.close()
            receipt = {'attempts': saved_attempts, 'progress': saved_progress, 'preserved': guard, 'owner': owner}
            (folder / 'validated.private.json').write_text(json.dumps(receipt, default=str), encoding='utf-8')
            if args.apply:
                w.commit()
            else:
                w.rollback()
        finally:
            w.close()
        verify = connect('development')
        try:
            actual_attempts = [r['row'] for r in verify.execute('SELECT to_jsonb(t) row FROM "Learner".subject_activity_attempts t WHERE id::text=ANY(%s)', [attempt_ids])]
            actual_progress = [r['row'] for r in verify.execute('SELECT to_jsonb(t) row FROM "Learner".learner_free_course_progress t WHERE id=ANY(%s)', [progress_ids])]
            ordered = lambda values: sorted(values, key=lambda r: str(r['id']))
            if ordered(actual_attempts) != ordered(saved_attempts if args.apply else []) or ordered(actual_progress) != ordered(saved_progress if args.apply else []):
                raise ValueError('Independent readback differs')
            if preserved(verify, owner, attempt_ids, progress_ids) != guard:
                raise ValueError('Preserved history differs after transaction')
        finally:
            verify.close()
        (folder / ('committed.private.json' if args.apply else 'rehearsed.private.json')).write_text(json.dumps(receipt, default=str), encoding='utf-8')
        print(json.dumps({'committed': args.apply, 'independent_readback': True, 'restored_activities': len(rows),
                          'added_hours': 0, 'private_receipt': folder.name}))
    finally:
        p.close()
        d.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__, 'sqlstate': getattr(error, 'sqlstate', None),
                          'constraint': getattr(getattr(error, 'diag', None), 'constraint_name', None)}))
        raise SystemExit(1)
