"""Local, scoped production-to-development progress recovery.

Defaults to rollback. Requires the existing reviewed local connection/gateway
helpers; never exports learner rows or changes production. Existing development
progress is retained. Run with --apply only after inspecting rehearsal output.
"""
import json
from pathlib import Path
import sys

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
OWNER = 314
ENROLMENT = 184
MODULE = 'MOD-202609211343157699387AACDDCD8A5B'
QUIZ_ATTEMPTS = [960820, 960829, 960834, 958164, 958171, 958143]


def run(apply=False):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / '.local/db04-e3-b-20261207'))
    from inspect_source import connect
    from audit_learner_parity import attendance_snapshot, install_attendance_snapshot
    attendance_rows = attendance_snapshot()

    production = connect('production')
    development = connect('development')
    try:
        source = production.execute('''SELECT * FROM "Learner".learner_progress_entries
            WHERE learner_id=%s AND (module_ref=%s OR id=ANY(%s)) AND deleted_at IS NULL
            ORDER BY id''', [OWNER, MODULE, QUIZ_ATTEMPTS]).fetchall()
        assert source, 'No source progress'
        development.rollback()
        development.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE READ WRITE')
        development.execute("SET LOCAL lock_timeout='5s'")
        development.execute("SET LOCAL statement_timeout='60s'")
        identity = development.execute('''SELECT current_database() AS db,
            current_setting('neon.branch_id',true) AS branch''').fetchone()
        assert identity == {'db': 'neondb', 'branch': 'br-raspy-sky-abvs8lq9'}
        for connection in (production, development):
            owner = connection.execute('''SELECT id FROM "Learner".learners
                WHERE id=%s AND enrolment_id=%s''', [OWNER, ENROLMENT]).fetchone()
            assert owner and owner['id'] == OWNER
        development.execute('SELECT id FROM "Learner".learners WHERE id=%s FOR UPDATE', [OWNER])
        existing = development.execute('''SELECT id,learner_id,component_ref,kind
            FROM "Learner".learner_progress_entries WHERE id=ANY(%s)''',
            [[row['id'] for row in source]]).fetchall()
        existing_ids = {row['id'] for row in existing}
        source_by_id = {row['id']: row for row in source}
        for row in existing:
            assert row['learner_id'] == OWNER
            assert all(row[field] == source_by_id[row['id']][field]
                       for field in ('component_ref', 'kind'))
        missing = [row for row in source if row['id'] not in existing_ids]
        assert len(missing) in (0, 1, 7, 36), 'Source/target drift requires inspection'
        session_refs = [row['time_tracking_session_ref'] for row in missing if row['time_tracking_session_ref']]
        sessions = {row['time_tracking_session_ref']: row for row in development.execute('''
            SELECT * FROM "Learner".learner_progress_entries
            WHERE time_tracking_session_ref=ANY(%s)''', [session_refs]).fetchall()}
        recovered = []
        for row in missing:
            equivalent = sessions.get(row['time_tracking_session_ref'])
            if equivalent:
                assert equivalent['learner_id'] == OWNER and equivalent['deleted_at'] is None
                assert all(equivalent[key] == row[key] for key in (
                    'component_ref', 'kind', 'claimed_seconds', 'verified_seconds',
                    'server_session_seconds', 'submitted_at', 'passed'))
            else:
                recovered.append(row)
        missing = recovered
        assert len(missing) in (0, 6, 35), 'Unexpected session identity reconciliation'
        for row in missing:
            if row['id'] not in QUIZ_ATTEMPTS:
                continue
            assert row['kind'] == 'quiz' and row['module_ref'] is None
            owned = development.execute('''SELECT DISTINCT q.quiz_id
                FROM "Learner".learner_training_plan_modules m
                JOIN "Learner".learner_training_plan_weeks w ON w.plan_module_id=m.id
                JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=w.id
                JOIN curriculum.components c ON c.id=pc.curriculum_component_id
                JOIN curriculum.quiz_component_links q ON q.component_id=c.id
                WHERE m.learner_id=%s AND m.curriculum_module_id=%s
                AND q.quiz_id::text=%s AND c.status='active' ''',
                [OWNER, MODULE, row['quiz_ref']]).fetchall()
            assert len(owned) == 1, 'Quiz not linked to owned active content'
        # entry_order is a local list position, not a cross-environment identity.
        # Append recovered rows without moving or overwriting local attempts.
        last_order = development.execute('''SELECT coalesce(max(entry_order),0) AS n
            FROM "Learner".learner_progress_entries WHERE learner_id=%s''', [OWNER]).fetchone()['n']
        missing = [dict(row, entry_order=last_order + offset)
                   for offset, row in enumerate(sorted(missing, key=lambda row: row['entry_order']), 1)]
        for row in missing:
            assert row['kind'] in ('component', 'video', 'quiz')
            assert not row['plan_component_id'] and not row['sync_run_id']
            assert not row['kbc_attendance_key']
        columns = development.execute('''SELECT column_name,data_type FROM information_schema.columns
            WHERE table_schema='Learner' AND table_name='learner_progress_entries'
            ORDER BY ordinal_position''').fetchall()
        common = [row['column_name'] for row in columns if row['column_name'] in source[0]]
        json_columns = {row['column_name'] for row in columns if row['data_type'] in ('json','jsonb')}
        baseline = development.execute('''SELECT md5(coalesce(string_agg(to_jsonb(p)::text,'' ORDER BY id),'')) AS hash,
            array_agg(id) AS ids FROM "Learner".learner_progress_entries p WHERE learner_id=%s''', [OWNER]).fetchone()
        max_id = development.execute('SELECT max(id) AS id FROM "Learner".learner_progress_entries').fetchone()['id']
        assert not missing or max(row['id'] for row in missing) < max_id, 'Sequence inspection required'
        statement = sql.SQL('INSERT INTO "Learner".learner_progress_entries ({}) OVERRIDING SYSTEM VALUE VALUES ({})').format(
            sql.SQL(',').join(map(sql.Identifier, common)),
            sql.SQL(',').join(sql.Placeholder() for _ in common))
        with development.cursor() as cursor:
            cursor.executemany(statement, [
                [Jsonb(row[key]) if key in json_columns and row[key] is not None else row[key]
                 for key in common] for row in missing])
        quiz_ids = [row['id'] for row in missing if row['kind'] == 'quiz']
        answers = production.execute('''SELECT * FROM "Learner".learner_quiz_answers
            WHERE progress_id=ANY(%s) ORDER BY id''', [quiz_ids]).fetchall()
        assert len(answers) == 20 * len(quiz_ids)
        assert not production.execute('''SELECT 1 FROM "Learner".learner_quiz_grade_corrections
            WHERE progress_id=ANY(%s)''', [quiz_ids]).fetchone()
        answer_ids = [answer['id'] for answer in answers]
        answer_id_map = {}
        for answer in answers:
            keys = [key for key in answer if key != 'id']
            insert = sql.SQL('INSERT INTO "Learner".learner_quiz_answers ({}) VALUES ({}) RETURNING id').format(
                sql.SQL(',').join(map(sql.Identifier, keys)),
                sql.SQL(',').join(sql.Placeholder() for _ in keys))
            new_id = development.execute(insert, [
                Jsonb(answer[key]) if key == 'result_snapshot' and answer[key] is not None else answer[key]
                for key in keys]).fetchone()['id']
            answer_id_map[answer['id']] = new_id
        for table in ('learner_quiz_chosen_answers', 'learner_quiz_correct_answers'):
            children = production.execute(sql.SQL('SELECT * FROM "Learner".{} WHERE quiz_answer_id=ANY(%s)').format(
                sql.Identifier(table)), [answer_ids]).fetchall()
            with development.cursor() as cursor:
                cursor.executemany(sql.SQL('INSERT INTO "Learner".{} (quiz_answer_id,position,answer_ref) VALUES (%s,%s,%s)').format(
                    sql.Identifier(table)), [[answer_id_map[child['quiz_answer_id']], child['position'], child['answer_ref']]
                                            for child in children])
        after = development.execute('''SELECT md5(coalesce(string_agg(to_jsonb(p)::text,'' ORDER BY id),'')) AS hash
            FROM "Learner".learner_progress_entries p WHERE id=ANY(%s)''', [baseline['ids']]).fetchone()
        assert baseline['hash'] == after['hash'], 'Existing progress changed'
        print(json.dumps({'inserted_production_progress': len(missing), 'existing_progress_preserved': True}), flush=True)

        # Use the inspected read-only service gateway over this transaction.
        # The writer connection remains owned by this outer transaction.
        sys.argv = ['parity-audit', 'development']
        namespace = {'__file__': str(ROOT / '.local/weekly-map-20261210/runtime.py'),
                     'repair_db': development}
        bootstrap = (ROOT / '.local/weekly-map-20261210/runtime.py').read_text().split(
            '\ntry:\n    from learner_api')[0]
        assert 'db=connect(env)' in bootstrap
        exec(compile(bootstrap.replace('db=connect(env)', 'db=repair_db'),
                     'reviewed_readonly_bootstrap', 'exec'), namespace)
        from learner_api import my_learning, canonical_learning
        install_attendance_snapshot(attendance_rows)
        from learner_api.models import EnrolmentUser
        from learner_api.journal_sources import learner_journal_reads
        with learner_journal_reads():
            source_learner = EnrolmentUser.all_learners.only(*my_learning.SOURCE_FIELDS).get(pk=ENROLMENT)
            owner = canonical_learning.require_profile(ENROLMENT)
            catalogue = my_learning.read_catalogue(source_learner, 'commercial', owner)
            card = next(row for row in catalogue['modules'] if row['id'] == 'current:' + MODULE)
            receipt = {key: card.get(key) for key in (
                'activityCount', 'completedActivityCount', 'actualHours', 'ksbProgress')}
            print(json.dumps({'projected_card': receipt}, default=str), flush=True)
            assert card['activityCount'] == 283
            # User chose to retain development decisions, not replace them with
            # production totals. These are the independently rehearsed results
            # of recovering only the missing attempts under development rules.
            assert card['completedActivityCount'] == 206, 'Unexpected completion projection'
            assert card['ksbProgress']['completed'] == 217
            assert card['ksbProgress']['total'] == 306
            assert card['ksbProgress']['percent'] == 70.92
            assert round(card['actualHours'] * 3600) == 389129, 'Unexpected hour projection'
        if apply:
            development.commit()
            print('COMMITTED: development progress recovery only.', flush=True)
        else:
            development.rollback()
            print('REHEARSAL PASS: rolled back.', flush=True)
    finally:
        development.rollback()
        development.close()
        production.rollback()
        production.close()


if __name__ == '__main__':
    apply = sys.argv[1:] == ['--apply']
    if sys.argv[1:] not in ([], ['--apply']):
        raise SystemExit('Usage: restore_ai_progress_parity.py [--apply]')
    try:
        run(apply)
    except Exception as error:
        # Never print a connection string, learner row or database error payload.
        import traceback
        print(json.dumps({'status': 'NOT_COMMITTED', 'error': type(error).__name__,
            'constraint': getattr(getattr(error, 'diag', None), 'constraint_name', None),
            'frames': [{'file': Path(frame.filename).name, 'line': frame.lineno}
                       for frame in traceback.extract_tb(error.__traceback__)[-5:]]}), flush=True)
        raise SystemExit(1)
