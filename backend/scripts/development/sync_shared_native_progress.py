"""Restore verified missing native inputs using the existing recovery guards.

Accepts a private candidate capture, rechecks both environments, and defaults to
preview. Quiz mode requires identical quiz/question definitions and copies the
complete answer graph. Assignments, live attendance and unmapped components
need their own workflows. Production connections are always verified read-only.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from psycopg import sql
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import restore_native_progress_inputs as recovery
from verified_later_inputs import transfer_state, later, _closed

QUIZ_TABLES = ('learner_quiz_answers', 'learner_quiz_chosen_answers',
               'learner_quiz_correct_answers', 'learner_quiz_grade_corrections')


def quiz_definitions(db, refs, development=False):
    query = '''SELECT id::text,md5(jsonb_build_array(title,version,questions,passing_grade,
        lesson_content,assessment_type)::text) fingerprint FROM curriculum.quizzes WHERE id::text=ANY(%s)'''
    if development:
        query += ''' AND free_course_week_id IS NULL AND NOT EXISTS(SELECT 1 FROM
            curriculum.free_programme_components f WHERE f.settings_json->>'quizId'=quizzes.id::text)'''
    return {r['id']: r['fingerprint'] for r in db.execute(query, [refs])}


def quiz_graph(db, progress_ids):
    result = {}
    for table in (QUIZ_TABLES[0], QUIZ_TABLES[3]):
        result[table] = [r['row'] for r in db.execute(sql.SQL(
            'SELECT to_jsonb(t) row FROM "Learner".{} t WHERE progress_id=ANY(%s) ORDER BY id'
        ).format(sql.Identifier(table)), [progress_ids])]
    answer_ids = [r['id'] for r in result[QUIZ_TABLES[0]]]
    for table in QUIZ_TABLES[1:3]:
        result[table] = [r['row'] for r in db.execute(sql.SQL(
            'SELECT to_jsonb(t) row FROM "Learner".{} t WHERE quiz_answer_id=ANY(%s) ORDER BY quiz_answer_id,position'
        ).format(sql.Identifier(table)), [answer_ids])]
    return result


def question_definitions(db, graph):
    ids = sorted({r['question_ref'] for r in graph[QUIZ_TABLES[0]] if r['question_ref'] is not None})
    return {r['id']: r['fingerprint'] for r in db.execute('''SELECT id,
        md5((to_jsonb(q)-ARRAY['created_at','updated_at'])::text) fingerprint
        FROM curriculum.quiz_questions q WHERE id=ANY(%s)''', [ids])}


def insert_quiz_graph(db, graph, progress_map):
    expected = {}
    answer_map = {}
    for table in QUIZ_TABLES:
        incoming = []
        for original in graph[table]:
            row = {k: v for k, v in original.items() if k != 'id'}
            if 'progress_id' in row:
                row['progress_id'] = progress_map[row['progress_id']]
            if 'quiz_answer_id' in row:
                row['quiz_answer_id'] = answer_map[row['quiz_answer_id']]
            incoming.append(row)
        if not incoming:
            expected[table] = []
            continue
        columns = sorted(incoming[0])
        relation = sql.Identifier('Learner', table)
        query = sql.SQL('INSERT INTO {} ({}) SELECT {} FROM jsonb_populate_recordset(NULL::{},%s) RETURNING to_jsonb({}.*) row').format(
            relation, sql.SQL(',').join(map(sql.Identifier, columns)),
            sql.SQL(',').join(map(sql.Identifier, columns)), relation, sql.Identifier(table))
        saved = [r['row'] for r in db.execute(query, [Jsonb(incoming)])]
        without_ids = [{k: v for k, v in r.items() if k != 'id'} for r in saved]
        ordered = lambda rows: sorted(json.dumps(r, sort_keys=True) for r in rows)
        if ordered(without_ids) != ordered(incoming):
            raise RuntimeError('Quiz answer graph changed during insertion')
        expected[table] = saved
        if table == QUIZ_TABLES[0]:
            local = {(r['progress_id'], r['position']): r['id'] for r in saved}
            answer_map = {r['id']: local[(progress_map[r['progress_id']], r['position'])] for r in graph[table]}
    return expected


def graph_digest(graph):
    return recovery.digest({k: sorted(json.dumps(r, sort_keys=True) for r in rows) for k, rows in graph.items()})


def instant(value):
    if value is None:
        return None
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = dt - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def represented(candidate, owner, records, sessions, provenance, free_components):
    """Same conservative duplicate boundary as the established recovery tool."""
    source = candidate['record']
    session = source.get('time_tracking_session_ref')
    if session and session in sessions:
        return True
    if (owner, 'progress:' + str(source['id'])) in provenance:
        return True
    if source.get('component_ref') in free_components:
        return True
    when = instant(source.get('submitted_at'))
    for row in records:
        if row['learner_id'] != owner or row['kind'] != source['kind']:
            continue
        same_time = when is not None and row['instant'] == when
        same_component = source.get('component_ref') is not None and row['component_ref'] == source['component_ref']
        same_quiz = bool(source.get('quiz_ref')) and row['quiz_ref'] == source['quiz_ref']
        if (not row['restored'] and same_time) or ((same_component or same_quiz) and (not row['restored'] or same_time)):
            return True
    return False


def available(db, candidates, owners):
    owner_ids = sorted({owners[r['uuid']]['id'] for r in candidates})
    records = db.execute('''SELECT learner_id,kind,component_ref,quiz_ref,
        (extract(epoch FROM submitted_at)*1000000)::bigint instant,
        source_payload->'production_native_restore' IS NOT NULL restored,
        source_payload #>> '{production_native_restore,source_progress_id}' restored_id,
        source_payload->>'original_source_ref' original_ref,source_activity_id
        FROM "Learner".learner_progress_entries WHERE learner_id=ANY(%s)''', [owner_ids]).fetchall()
    by_owner = {}
    provenance = set()
    for row in records:
        by_owner.setdefault(row['learner_id'], []).append(row)
        for ref in (row['original_ref'], row['source_activity_id']):
            if ref:
                provenance.add((row['learner_id'], ref))
        if row['restored_id']:
            provenance.add((row['learner_id'], 'progress:' + row['restored_id']))
    refs = db.execute('''SELECT learner_id,source_activity_id,source_payload->>'original_source_ref' original_ref
        FROM "Learner".learner_activity_sources WHERE learner_id=ANY(%s)
        AND (source_activity_id LIKE 'progress:%%' OR source_payload->>'original_source_ref' LIKE 'progress:%%')''', [owner_ids])
    for row in refs:
        for ref in (row['source_activity_id'], row['original_ref']):
            if ref:
                provenance.add((row['learner_id'], ref))
    wanted_sessions = [r['record']['time_tracking_session_ref'] for r in candidates if r['record'].get('time_tracking_session_ref')]
    sessions = {r['session'] for r in db.execute('''SELECT time_tracking_session_ref session
        FROM "Learner".learner_progress_entries WHERE time_tracking_session_ref=ANY(%s)''', [wanted_sessions])}
    free = {r['id'] for r in db.execute('SELECT id FROM curriculum.free_programme_components')}
    return [r for r in candidates if not represented(r, owners[r['uuid']]['id'],
            by_owner.get(owners[r['uuid']]['id'], []), sessions, provenance, free)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--candidate-file', required=True, type=Path)
    parser.add_argument('--quiz-workflow', action='store_true')
    parser.add_argument('--post-transfer', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rehearse', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    original = json.loads(args.candidate_file.read_text(encoding='utf-8'))
    if len({r['record']['id'] for r in original}) != len(original):
        raise RuntimeError('Duplicate candidate identity')
    p, d = recovery.connect('production'), recovery.connect('development')
    try:
        current_source = recovery.snapshot(p, [r['record']['id'] for r in original])
        if current_source != {r['record']['id']: r for r in original}:
            raise RuntimeError('Production changed since candidate capture')
        owners = recovery.owners(d)
        if any(r['uuid'] not in owners for r in original):
            raise RuntimeError('Candidate is not a shared learner')
        selected = available(d, original, owners)
        selected.sort(key=lambda r: (r['uuid'], r['record']['entry_order'], r['record']['id']))
        print(json.dumps({'stage': 'verified_candidates', 'rows': len(selected),
                          'learners': len({r['uuid'] for r in selected})}), flush=True)
        if not selected or not (args.rehearse or args.apply):
            return
        source_ids = [r['record']['id'] for r in selected]
        ids = sorted({owners[r['uuid']]['id'] for r in selected})
        source_transfers = transfer_state(p) if args.post_transfer else None
        destination_transfers = transfer_state(d) if args.post_transfer else None
        if args.post_transfer:
            if not all(later(source_transfers, destination_transfers, r) for r in selected):
                raise RuntimeError('Original transfer history or later activity does not match')
            scopes = [dict(key=r['record']['id'], learner_id=recovery.native_scope(r, owners)[0],
                           report_month=recovery.native_scope(r, owners)[1]) for r in selected]
            if _closed(d, scopes):
                raise RuntimeError('Post-transfer activity belongs to a protected month')
        graph, quiz_refs, source_definitions, source_questions = None, [], {}, {}
        if args.quiz_workflow:
            quiz_refs = sorted({r['record']['quiz_ref'] for r in selected})
            source_definitions = quiz_definitions(p, quiz_refs)
            if set(source_definitions) != set(quiz_refs) or quiz_definitions(d, quiz_refs, True) != source_definitions:
                raise RuntimeError('Quiz definitions differ; do not import attempts into changed tests')
            graph = quiz_graph(p, source_ids)
            source_questions = question_definitions(p, graph)
            if question_definitions(d, graph) != source_questions:
                raise RuntimeError('Question ownership or content differs')
        folder = recovery.secure_folder('native-input-reference')
        (folder / 'preimages.private.json').write_text(json.dumps(selected), encoding='utf-8')
        w = recovery.dev_writer()
        try:
            recovery.lock_journal_scopes(w, [recovery.native_scope(r, owners) for r in selected])
            w.execute('LOCK TABLE ' + ','.join(recovery.PROTECTED_TABLES) + ' IN SHARE ROW EXCLUSIVE MODE')
            if args.post_transfer:
                w.execute('LOCK TABLE "Learner".progress_transfer_items IN SHARE ROW EXCLUSIVE MODE')
                if transfer_state(w) != destination_transfers or _closed(w, scopes):
                    raise RuntimeError('Transfer history or month protection changed')
            if args.quiz_workflow:
                w.execute('LOCK TABLE curriculum.quizzes,curriculum.quiz_questions,curriculum.free_programme_components,' +
                          ','.join('"Learner".' + t for t in QUIZ_TABLES) + ' IN SHARE ROW EXCLUSIVE MODE')
                if quiz_definitions(w, quiz_refs, True) != source_definitions or question_definitions(w, graph) != source_questions:
                    raise RuntimeError('Quiz definition changed before import')
            current = recovery.owners(w)
            if any(current.get(r['uuid']) != owners[r['uuid']] for r in selected):
                raise RuntimeError('Destination identity changed')
            if available(w, selected, current) != selected:
                raise RuntimeError('New destination input appeared; rerun preview')
            components = {r['id']: r for r in w.execute('''SELECT id,module_catalogue_id,
                to_jsonb(c)->>'deleted_at' deleted_at FROM curriculum.components c
                WHERE id=ANY(%s) FOR SHARE''', [list({r['record']['component_ref'] for r in selected})])}
            for row in selected:
                record = row['record']
                definition = components.get(record['component_ref'])
                if args.quiz_workflow:
                    if record['kind'] not in {'quiz', 'quiz_reading'} or record['component_ref'] or record['module_ref'] or record['component_link_source'] != 'quiz_ref':
                        raise RuntimeError('Expected a standalone original quiz attempt')
                    definition = {'id': record['quiz_ref'], 'module_catalogue_id': None}
                elif record['kind'] not in {'component', 'video', 'quiz_reading'}:
                    raise RuntimeError('Separate attempt workflow requires its own complete graph')
                admission_owner = current[row['uuid']]
                if args.post_transfer:
                    admission_owner = {**admission_owner, 'transferred': False}
                if recovery.input_problem(record, admission_owner, definition):
                    raise RuntimeError('Native admission guard failed')
            preserved = recovery.preserved_state(w, ids)
            history = recovery.history_state(w, ids, [])
            schema = {r['attname'] for r in w.execute('''SELECT attname FROM pg_attribute
                WHERE attrelid=to_regclass(%s) AND attnum>0 AND NOT attisdropped''', [recovery.TABLE])}
            orders = {r['learner_id']: r['last_order'] for r in w.execute('''SELECT learner_id,
                coalesce(max(entry_order),0) last_order FROM "Learner".learner_progress_entries
                WHERE learner_id=ANY(%s) GROUP BY learner_id''', [ids])}
            prepared = []
            for candidate in selected:
                source = candidate['record']
                owner = current[candidate['uuid']]['id']
                orders[owner] = orders.get(owner, 0) + 1
                row = {k: v for k, v in source.items() if k in schema and k not in
                       {'id', 'learner_id', 'entry_order', 'ssot_created_at', 'ssot_updated_at'}}
                row.update(learner_id=owner, entry_order=orders[owner])
                row['source_payload'] = {**(source.get('source_payload') or {}), 'production_native_restore': {
                    'actor': folder.name, 'source_progress_id': source['id'],
                    'source_entry_order': source['entry_order'], 'source_fingerprint': recovery.digest(source)}}
                prepared.append((candidate, row))
            print(json.dumps({'stage': 'inserting_verified_inputs', 'rows': len(prepared)}), flush=True)
            mapping = recovery.insert_inputs(w, prepared)
            inserted = [r['destination_id'] for r in mapping]
            if args.post_transfer and any(str(r['destination_id']) in (t['frozen'] or [])
                    for r in mapping for t in destination_transfers.get(r['owner_uuid'], [])):
                raise RuntimeError('Generated ID overlaps frozen transfer history')
            saved_graph = None
            if args.quiz_workflow:
                saved_graph = insert_quiz_graph(w, graph, {r['source_id']: r['destination_id'] for r in mapping})
                if graph_digest(quiz_graph(w, inserted)) != graph_digest(saved_graph):
                    raise RuntimeError('Inserted quiz answers failed verification')
            suppressed = {}
            for table in ('shared_reward_outbox', 'shared_reward_saved_progress'):
                suppressed[table] = w.execute('DELETE FROM "Engagement".' + table + ' WHERE progress_id=ANY(%s)', [inserted]).rowcount
            if recovery.preserved_state(w, ids) != preserved or recovery.history_state(w, ids, inserted) != history:
                raise RuntimeError('Existing learner history changed; rollback required')
            fresh = recovery.connect('production')
            try:
                if recovery.snapshot(fresh, source_ids) != {r['record']['id']: r for r in selected}:
                    raise RuntimeError('Production changed before commit')
                if args.post_transfer and transfer_state(fresh) != source_transfers:
                    raise RuntimeError('Production transfer history changed')
                if args.quiz_workflow and (quiz_graph(fresh, source_ids) != graph
                        or quiz_definitions(fresh, quiz_refs) != source_definitions
                        or question_definitions(fresh, graph) != source_questions):
                    raise RuntimeError('Production quiz or answer graph changed before commit')
            finally:
                fresh.close()
            receipt = {'mapping': mapping, 'suppressed_replay_queues': suppressed,
                       'preserved': preserved, 'history': history, 'owners': ids}
            if args.quiz_workflow:
                receipt['quiz_graph'] = saved_graph
            (folder / 'validated.private.json').write_text(json.dumps(receipt), encoding='utf-8')
            if args.apply:
                w.commit()
            else:
                w.rollback()
            (folder / ('committed.private.json' if args.apply else 'rehearsed.private.json')).write_text(json.dumps(receipt), encoding='utf-8')
        except BaseException:
            w.rollback()
            raise
        finally:
            w.close()
        verify = recovery.connect('development')
        try:
            saved = recovery.snapshot(verify, inserted)
            expected = {r['destination_id']: r['record'] for r in mapping} if args.apply else {}
            if {k: r['record'] for k, r in saved.items()} != expected:
                raise RuntimeError('Posttransaction input verification failed')
            if args.quiz_workflow:
                expected_graph = saved_graph if args.apply else {table: [] for table in QUIZ_TABLES}
                if graph_digest(quiz_graph(verify, inserted)) != graph_digest(expected_graph):
                    raise RuntimeError('Posttransaction quiz graph verification failed')
            if recovery.preserved_state(verify, ids) != preserved or recovery.history_state(verify, ids, inserted) != history:
                raise RuntimeError('Posttransaction history verification failed')
            if args.post_transfer and transfer_state(verify) != destination_transfers:
                raise RuntimeError('Frozen transfer history changed')
        finally:
            verify.close()
        print(json.dumps({'status': 'COMMITTED_AND_VERIFIED' if args.apply else 'REHEARSAL_ROLLED_BACK',
                          'rows': len(inserted), 'learners': len(ids), 'private_evidence': str(folder)}), flush=True)
    finally:
        p.close()
        d.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'error': type(error).__name__, 'guard': str(error) if type(error) is RuntimeError else None,
                          'sqlstate': getattr(error, 'sqlstate', None)}), flush=True)
        raise SystemExit(1)
