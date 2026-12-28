"""Restore missing native quiz history into its explicitly copied Free activity.

Zero-hour copied components only. No module, existing attempt, signature,
programme ledger or content changes. Private preimages and rollback by default.
"""
import argparse
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid5, NAMESPACE_URL

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from apply_completed_hours_correction import connect, dev_writer, digest
from restore_production_plan_coverage import secure_folder
from psycopg.types.json import Jsonb
from sync_shared_native_progress import quiz_definitions, quiz_graph, question_definitions
from restore_native_progress_inputs import snapshot


def admission(source, target):
    if source.get('kind') != 'quiz' or source.get('passed') is not True or not source.get('submitted_at') or source.get('deleted_at'):
        return 'not_original_completed_quiz'
    if source.get('source_system'):
        return 'not_native'
    if not target or target['type'] != 'quiz' or Decimal(str(target['expected_otjh'])) != 0:
        return 'unverified_or_hours_bearing_target'
    match = re.fullmatch(r'FREECOMP-(?:MM|MBA|MOVE)-(COMP-.+)', target['id'])
    if not match or match[1] != target['original_component']:
        return 'unverified_component_lineage'
    if str(source.get('quiz_ref')) != str(target['quiz_id']):
        return 'quiz_identity'
    grade = Decimal(str(source.get('grade')))
    if not grade.is_finite() or not 0 <= grade <= 1:
        return 'invalid_original_grade'
    return None


def target(db, row):
    return db.execute('''SELECT c.id,c.type,c.expected_otjh,w.course_id,
        c.settings_json->>'linkedQuizId' quiz_id,%s::text original_component
        FROM curriculum.free_programme_components c
        JOIN curriculum.free_course_weeks w ON w.id=c.free_module_id
        JOIN curriculum.free_courses course ON course.id=w.course_id
        WHERE c.id=%s AND c.deleted_at IS NULL AND w.deleted_at IS NULL
          AND w.status='active' AND course.status='active' ''',
        [row['source_component'], row['free_component']]).fetchone()


def preserved(db, owner, new_attempts=(), new_progress=()):
    result = {}
    for table in ('learner_progress_entries', 'learner_monthly_targets', 'learner_monthly_signatures',
                  'manual_month_finalization_events', 'learning_reflection_submissions',
                  'learner_free_courses', 'subject_activity_attempts', 'learner_free_course_progress'):
        extra, params = '', [owner]
        excluded = new_attempts if table == 'subject_activity_attempts' else new_progress if table == 'learner_free_course_progress' else ()
        if excluded:
            extra = ' AND NOT (id::text=ANY(%s))'
            params.append([str(value) for value in excluded])
        result[table] = db.execute('SELECT count(*) n,md5(string_agg(md5(to_jsonb(t)::text),\'\' ORDER BY id)) hash FROM "Learner".'
            + table + ' t WHERE learner_id=%s' + extra, params).fetchone()
    return result


def attempt_values(original, component, graph, owner, actor):
    source = original['record']
    attempt_id = str(uuid5(NAMESPACE_URL, 'production-native-free:' + original['uuid'] + ':' + str(source['id']) + ':' + component['id']))
    own_answers = [r for r in graph['learner_quiz_answers'] if r['progress_id'] == source['id']]
    answer_ids = {r['id'] for r in own_answers}
    own_graph = {name: [r for r in rows if r.get('progress_id') == source['id'] or r.get('quiz_answer_id') in answer_ids]
                 for name, rows in graph.items()}
    answers = {}
    for answer in own_answers:
        chosen = [r['answer_ref'] for r in own_graph['learner_quiz_chosen_answers'] if r['quiz_answer_id'] == answer['id']]
        answers[str(answer['question_ref'])] = chosen or answer['chosen_answer_ref']
    return {
        'id': attempt_id, 'learner_id': owner, 'free_component_ref': component['id'],
        'source_activity_snapshot': {'free_component_ref': component['id'], 'free_course_ref': component['course_id'], 'quiz_id': component['quiz_id']},
        'kind': 'quiz', 'definition': {'catalogue_kind': 'free_course_quiz', 'historical_import': True,
            'source_system': 'production_native', 'source_progress': source, 'original_answer_graph': own_graph, 'restoration_actor': actor},
        'answers': answers, 'score_percent': str(Decimal(str(source['grade'])) * 100),
        'passed': True, 'completed': True, 'started_at': source.get('started_at'), 'submitted_at': source['submitted_at'],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.manifest.resolve().is_relative_to(private):
        raise ValueError('Private manifest required')
    manifest = json.loads(args.manifest.read_text())
    if len(manifest) != 1:
        raise ValueError('One exact owner/activity graph per transaction')
    row = manifest[0]
    p, d = connect('production'), connect('development')
    try:
        original = snapshot(p, [row['source_progress']])[row['source_progress']]
        if original['uuid'] != row['uuid']:
            raise ValueError('Source owner mismatch')
        component = target(d, row)
        if admission(original['record'], component):
            raise ValueError('Source/target admission failed')
        source_component = p.execute('''SELECT id,module_catalogue_id,week_id,type FROM curriculum.components
            WHERE id=%s AND deleted_at IS NULL''', [row['source_component']]).fetchone()
        if not source_component or source_component['type'] != 'quiz':
            raise ValueError('Missing active original component')
        linked = p.execute('''SELECT coalesce((SELECT q.quiz_id::text FROM curriculum.quiz_component_links q
            WHERE q.component_id=c.id ORDER BY q.id LIMIT 1),c.settings_json->>'linkedQuizId') quiz_id
            FROM curriculum.components c WHERE c.id=%s''', [row['source_component']]).fetchone()
        if linked['quiz_id'] != component['quiz_id']:
            raise ValueError('Original quiz mapping differs')
        refs = [component['quiz_id']]
        definitions = quiz_definitions(p, refs)
        graph = quiz_graph(p, [row['source_progress']])
        questions = question_definitions(p, graph)
        if len(definitions) != 1 or definitions != quiz_definitions(d, refs) or questions != question_definitions(d, graph):
            raise ValueError('Quiz or question definitions changed')
        folder = secure_folder('my-progress-free-native-quiz')
        (folder / 'preimages.private.json').write_text(json.dumps({'manifest': row, 'source': original,
            'component': component, 'quiz_definitions': definitions, 'graph': graph}, default=str), encoding='utf-8')
        w = dev_writer()
        try:
            w.execute('''LOCK TABLE "Learner".subject_activity_attempts,"Learner".learner_free_course_progress,
                "Learner".learner_free_courses,"Learner".learner_free_course_historical_activities IN SHARE ROW EXCLUSIVE MODE''')
            w.execute('LOCK TABLE curriculum.quizzes,curriculum.quiz_questions,curriculum.free_programme_components,curriculum.free_course_weeks,curriculum.free_courses IN SHARE MODE')
            owner = w.execute('SELECT id FROM ONLY "Learner".learners WHERE uuid::text=%s FOR UPDATE', [row['uuid']]).fetchone()['id']
            if target(w, row) != component or quiz_definitions(w, refs) != definitions or question_definitions(w, graph) != questions:
                raise ValueError('Target definition drift')
            assignments = w.execute('SELECT id FROM "Learner".learner_free_courses WHERE learner_id=%s AND free_course_ref=%s', [owner, component['course_id']]).fetchall()
            if len(assignments) != 1:
                raise ValueError('Current course ownership is not unique')
            for table, field in (('subject_activity_attempts', 'free_component_ref'), ('learner_free_course_progress', 'component_ref')):
                if w.execute('SELECT 1 FROM "Learner".' + table + ' WHERE learner_id=%s AND ' + field + '=%s LIMIT 1', [owner, component['id']]).fetchone():
                    raise ValueError('Existing history must not be overwritten')
            if w.execute('SELECT 1 FROM "Learner".learner_free_course_historical_activities WHERE assignment_id=%s AND existing_free_component_ref=%s', [assignments[0]['id'], component['id']]).fetchone():
                raise ValueError('Historical-only membership is immutable')
            guard = preserved(w, owner)
            source = original['record']
            attempt_id = str(uuid5(NAMESPACE_URL, 'production-native-free:' + row['uuid'] + ':' + str(row['source_progress']) + ':' + component['id']))
            answers = {}
            for answer in graph['learner_quiz_answers']:
                chosen = [r['answer_ref'] for r in graph['learner_quiz_chosen_answers'] if r['quiz_answer_id'] == answer['id']]
                answers[str(answer['question_ref'])] = chosen or answer['chosen_answer_ref']
            definition = {'catalogue_kind': 'free_course_quiz', 'historical_import': True,
                          'source_system': 'production_native', 'source_progress': source,
                          'original_answer_graph': graph, 'restoration_actor': folder.name}
            attempt = w.execute('''INSERT INTO "Learner".subject_activity_attempts
                (id,learner_id,free_component_ref,source_activity_snapshot,kind,definition,answers,
                 score_percent,passed,completed,started_at,submitted_at)
                VALUES(%s,%s,%s,%s,'quiz',%s,%s,%s,true,true,%s,%s) RETURNING to_jsonb(subject_activity_attempts) row''',
                [attempt_id, owner, component['id'], Jsonb({'free_component_ref': component['id'], 'free_course_ref': component['course_id'], 'quiz_id': component['quiz_id']}),
                 Jsonb(definition), Jsonb(answers), Decimal(str(source['grade'])) * 100,
                 source.get('started_at'), source['submitted_at']]).fetchone()['row']
            progress = w.execute('''INSERT INTO "Learner".learner_free_course_progress
                (learner_id,component_ref,free_course_ref,completed_at,status,is_completed,activity_state)
                VALUES(%s,%s,%s,%s,'active',true,'completed') RETURNING to_jsonb(learner_free_course_progress) row''',
                [owner, component['id'], component['course_id'], source['submitted_at']]).fetchone()['row']
            if preserved(w, owner, [attempt_id], [progress['id']]) != guard:
                raise ValueError('Existing programme or Free history changed')
            fresh = connect('production')
            try:
                if snapshot(fresh, [row['source_progress']])[row['source_progress']] != original or quiz_graph(fresh, [row['source_progress']]) != graph or quiz_definitions(fresh, refs) != definitions or question_definitions(fresh, graph) != questions:
                    raise ValueError('Production drift')
            finally:
                fresh.close()
            receipt = {'attempt': attempt, 'progress': progress, 'preserved': guard, 'owner': owner}
            (folder / 'validated.private.json').write_text(json.dumps(receipt, default=str), encoding='utf-8')
            if args.apply:
                w.commit()
            else:
                w.rollback()
        finally:
            w.close()
        verify = connect('development')
        try:
            actual_attempt = verify.execute('SELECT to_jsonb(t) row FROM "Learner".subject_activity_attempts t WHERE id=%s', [attempt_id]).fetchone()
            actual_progress = verify.execute('SELECT to_jsonb(t) row FROM "Learner".learner_free_course_progress t WHERE id=%s', [progress['id']]).fetchone()
            if (actual_attempt != ({'row': attempt} if args.apply else None) or actual_progress != ({'row': progress} if args.apply else None)
                    or preserved(verify, owner, [attempt_id], [progress['id']]) != guard):
                raise ValueError('Independent readback differs')
        finally:
            verify.close()
        (folder / ('committed.private.json' if args.apply else 'rehearsed.private.json')).write_text(json.dumps(receipt, default=str), encoding='utf-8')
        print(json.dumps({'committed': args.apply, 'independent_readback': True, 'quiz_attempts': 1,
                          'completed_free_activities': 1, 'added_hours': 0, 'private_receipt': folder.name}))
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
