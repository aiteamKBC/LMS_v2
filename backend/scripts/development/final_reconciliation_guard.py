"""Bounded Dev-only manifest executor; Production is always SELECT-only.

The manifest is prepared separately. Rehearsal rolls back all data changes;
apply requires the exact successful rehearsal digest. No application startup,
external services, trigger disabling, or existing credit updates. One explicitly
manifested historical duration can use the established exact-row exception.
"""
import argparse
import hashlib
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from apply_completed_hours_correction import connect, dev_writer
from psycopg import sql
from psycopg.types.json import Jsonb

TABLES = {
    'submissions': ('Learner', 'learning_reflection_submissions', ('id',)),
    'extras': ('Learner', 'extra_activities', ('id',)),
    'evidence': ('Learner', 'evidence_files', ('id',)),
    'ksb': ('Learner', 'ksb_learner_progress', ('progress_id', 'position')),
    'progress': ('Learner', 'learner_progress_entries', ('id',)),
    'quiz_answers': ('Learner', 'learner_quiz_answers', ('id',)),
    'quiz_correct': ('Learner', 'learner_quiz_correct_answers', ('quiz_answer_id', 'position')),
    'quiz_chosen': ('Learner', 'learner_quiz_chosen_answers', ('quiz_answer_id', 'position')),
    'quiz_grades': ('Learner', 'learner_quiz_grade_corrections', ('id',)),
}
PROTECTED = [
    ('Learner', 'learners'),
    ('Learner', 'learner_submission_counters'),
    ('Learner', 'learner_training_plan_modules'),
    ('Learner', 'learner_training_plan_weeks'),
    ('Learner', 'learner_training_plan_components'),
    ('Learner', 'learner_monthly_signatures'),
    ('Learner', 'monthly_audit_signoffs'), ('Audit', 'monthly_audit_signoffs'),
    ('Learner', 'manual_month_finalization_events'),
    ('Learner', 'progress_transfer_requests'), ('Learner', 'progress_transfer_items'),
    ('Learner', 'learner_activity_reporting_segments'),
    ('Learner', 'learner_activity_sources'),
    ('Learner', 'learner_free_courses'),
    ('Learner', 'learner_free_course_historical_activities'),
    ('curriculum', 'components'), ('curriculum', 'weeks'), ('curriculum', 'modules'),
    ('curriculum', 'quizzes'), ('curriculum', 'quiz_questions'), ('curriculum', 'quiz_answers'),
    ('curriculum', 'quiz_component_links'), ('curriculum', 'ksb_component_mappings'),
    ('curriculum', 'live_sessions'), ('curriculum', 'live_session_occurrences'),
    ('curriculum', 'live_session_learner_attendance'), ('curriculum', 'free_programme_components'),
    ('Engagement', 'shared_reward_outbox'), ('Engagement', 'shared_reward_saved_progress'),
]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(folder, name, value):
    (folder / name).write_text(json.dumps(value, indent=2, default=str), encoding='utf-8')


def require(value, message):
    if not value:
        raise RuntimeError(message)


def key(row, keys):
    return ':'.join(str(row[k]) for k in keys)


def validate(manifest):
    operations = manifest['operations']
    require(0 < len(operations) <= 500, 'Bounded nonempty manifest required')
    seen = set()
    exception = manifest.get('duration_exception')
    if exception:
        matching = [r for r in operations if r['table'] == 'extras' and r['mode'] == 'insert' and r['data']['id'] == exception['id']]
        require(len(matching) == 1, 'Exact historical duration row required')
        r = matching[0]['data']
        require(r['learner_id'] == exception['owner'] and r['source_reflection_id'] == exception['source'] and r['requested_minutes'] == exception['minutes'] == 3690 and r['status'] == 'pending', 'Historical duration exception exceeds verified row')
    for item in operations:
        table, mode = item['table'], item['mode']
        require(table in TABLES and mode in ('insert', 'update'), 'Unsupported operation')
        require(not (table == 'progress' and mode != 'insert'), 'Existing credit is immutable')
        require(not (table == 'submissions' and mode != 'insert'), 'Existing submissions are immutable')
        require(not (table.startswith('quiz_') and mode != 'insert'), 'Existing quiz history is immutable')
        if item.get('symbol'):
            prefix = {'progress': '$progress:', 'quiz_answers': '$quiz_answer:'}.get(table)
            require(prefix is not None and item['symbol'].startswith(prefix), 'Unsupported generated identity')
        if mode == 'update':
            fields = set(item['changes'])
            allowed = {'ksb': {'weight'}, 'evidence': {'progress_entry_id'},
                       'extras': {'status', 'approved_minutes', 'requested_minutes', 'description',
                                  'activity_date', 'review_note', 'reviewed_by', 'reviewed_at',
                                  'submitted_at', 'files', 'reflection_payload', 'history',
                                  'progress_entry_id', 'version', 'updated_at'}}
            require(fields and fields <= allowed.get(table, set()), 'Update exceeds allowed fields')
            require(table != 'evidence' or item['before'].get('progress_entry_id') is None,
                    'Existing evidence credit pointer must be retained')
            if table == 'extras' and 'version' in fields:
                require(item['changes']['version'] == item['before']['version'] + 1,
                        'Extra revision must advance exactly once')
        identity = (table, item.get('symbol') or key(item.get('before') or item['data'], TABLES[table][2]))
        require(identity not in seen, 'Duplicate manifest identity')
        seen.add(identity)
    return operations


def resolve(value, symbols):
    if isinstance(value, str) and value.startswith(('$progress:', '$quiz_answer:')):
        require(value in symbols, 'Unresolved new progress symbol')
        return symbols[value]
    if isinstance(value, list):
        return [resolve(v, symbols) for v in value]
    if isinstance(value, dict):
        return {k: resolve(v, symbols) for k, v in value.items()}
    return value


def selected(db, table, row):
    schema, name, keys = TABLES[table]
    where = sql.SQL(' AND ').join(sql.SQL('{}=%s').format(sql.Identifier(k)) for k in keys)
    result = db.execute(sql.SQL('SELECT to_jsonb(t) r FROM {} t WHERE {}').format(
        sql.Identifier(schema, name), where), [row[k] for k in keys]).fetchall()
    require(len(result) <= 1, 'Ambiguous primary identity')
    return result[0]['r'] if result else None


def fingerprint(db, schema, table, excluded=(), keys=('id',), cache_owners=(), omit=()):
    ident = sql.Identifier(schema, table)
    expression = sql.SQL("to_jsonb(t)")
    parameters = []
    if omit:
        expression = sql.SQL('to_jsonb(t)-%s::text[]')
        parameters.append(list(omit))
    if cache_owners:
        expression = sql.SQL("CASE WHEN learner_id=ANY(%s) THEN to_jsonb(t)-ARRAY['actual_seconds_total','actual_updated_at','actual_summary'] ELSE to_jsonb(t) END")
        parameters.append(list(cache_owners))
    predicate = sql.SQL('')
    if excluded:
        joined = sql.SQL("||':'||").join(sql.SQL('{}::text').format(sql.Identifier(k)) for k in keys)
        predicate = sql.SQL(' WHERE NOT (({})=ANY(%s))').format(joined)
        parameters.append(sorted(excluded))
    query = sql.SQL("SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) hash FROM (SELECT md5(({})::text) h FROM {} t{}) x").format(expression, ident, predicate)
    return db.execute(query, parameters).fetchone()


def state(db, exclusions, owners):
    result = {}
    for tag, (schema, name, keys) in TABLES.items():
        result[tag] = fingerprint(db, schema, name, exclusions.get(tag, ()), keys)
    for schema, name in PROTECTED:
        result[schema + '.' + name] = fingerprint(db, schema, name)
    result['monthly_targets'] = fingerprint(db, 'Learner', 'learner_monthly_targets', cache_owners=owners)
    result['monthly_targets_without_cache'] = fingerprint(db, 'Learner', 'learner_monthly_targets', omit=('actual_seconds_total', 'actual_updated_at', 'actual_summary'))
    result['reward_jobs_without_retry_metadata'] = fingerprint(db, 'Engagement', 'shared_reward_outbox', omit=('attempts', 'reason', 'checked_at'))
    return result


def verify_sources(manifest):
    p = connect('production')
    try:
        if manifest.get('quiz_source_graph'):
            from sync_shared_native_progress import quiz_graph
            graph = manifest['quiz_source_graph']
            require(quiz_graph(p, graph['progress_ids']) == graph['rows'], 'Source quiz history changed')
        for group in manifest['source_guards']:
            schema, table = group['schema'], group['table']
            require((schema, table) in {('Learner', 'learning_reflection_submissions'),
                    ('Learner', 'learner_progress_entries'), ('Learner', 'learner_progress_ksbs'),
                    ('Learner', 'evidence_files'), ('Learner', 'learners'),
                    ('Learner', 'learner_quiz_answers'), ('Learner', 'learner_quiz_correct_answers'),
                    ('Learner', 'learner_quiz_chosen_answers'), ('Learner', 'learner_quiz_grade_corrections'),
                    ('curriculum', 'quizzes'), ('curriculum', 'quiz_questions'), ('curriculum', 'quiz_answers'),
                    ('curriculum', 'live_session_learner_attendance')}, 'Unsupported source guard')
            keys = group['keys']
            for item in group['rows']:
                where = sql.SQL(' AND ').join(sql.SQL('{}=%s').format(sql.Identifier(k)) for k in keys)
                rows = p.execute(sql.SQL('SELECT to_jsonb(t) r FROM {} t WHERE {}').format(
                    sql.Identifier(schema, table), where), [item[k] for k in keys]).fetchall()
                require(len(rows) == 1 and rows[0]['r'] == item, 'Production source changed')
    finally:
        p.close()


def verify_dev_guards(db, manifest):
    if manifest.get('native_candidates'):
        from sync_shared_native_progress import available
        candidates = manifest['native_candidates']
        identities = {r['uuid']: {'id':r['owner']} for r in candidates}
        available_rows = available(db, candidates, identities)
        require({r['record']['id'] for r in available_rows} == {r['record']['id'] for r in candidates}, 'Native activity or timing identity already represented')
    if manifest.get('protected_scopes'):
        from preview_month_scoped_hours import protected_scopes
        require(not protected_scopes(db, manifest['protected_scopes']), 'Reporting month or transfer is protected')
    for guard in manifest.get('absence_guards', []):
        if guard['kind'] == 'attendance_credit':
            require(not db.execute('''SELECT 1 FROM "Learner".learner_progress_entries p
                WHERE p.learner_id=%s AND p.accepted AND p.deleted_at IS NULL
                AND (p.kind='attendance' OR p.kbc_attendance_key IS NOT NULL OR p.component_type='live_session')
                AND greatest(coalesce(p.actual_seconds,0),coalesce(p.verified_seconds,0),coalesce(p.claimed_seconds,0))>0
                AND (p.component_ref=%s OR position(%s in coalesce(p.source_activity_id,''))>0
                  OR position(%s in coalesce(p.source_payload::text,''))>0) LIMIT 1''',
                [guard['owner'],guard['component'],guard['occurrence'],guard['occurrence']]).fetchone(), 'Attendance or session credit already exists')
        elif guard['kind'] == 'blob':
            require(not db.execute('SELECT 1 FROM "Learner".evidence_files WHERE blob_name=%s', [guard['value']]).fetchone(), 'Blob identity appeared')
        elif guard['kind'] == 'submission':
            require(not db.execute('SELECT 1 FROM "Learner".learning_reflection_submissions WHERE learner_id=%s AND activity_id=%s', [guard['owner'], guard['activity']]).fetchone(), 'Activity submission appeared')
            require(not db.execute('SELECT 1 FROM "Learner".extra_activities WHERE source_reflection_id=%s', [guard['source']]).fetchone(), 'Migration representation appeared')
        elif guard['kind'] == 'extra':
            require(not db.execute('SELECT 1 FROM "Learner".extra_activities WHERE source_reflection_id=%s OR id=%s', [guard['source'], guard['id']]).fetchone(), 'Extra representation appeared')
            require(not db.execute('SELECT 1 FROM "Learner".learning_reflection_submissions WHERE id=%s OR (learner_id=%s AND activity_id=%s)', [guard['source'], guard['owner'], guard['activity']]).fetchone(), 'Extra submission appeared')
        else:
            raise RuntimeError('Unknown absence guard')
    for group in manifest.get('dev_guards', []):
        schema, table = group['schema'], group['table']
        require(schema in ('Learner', 'curriculum'), 'Invalid guard schema')
        for item in group['rows']:
            where = sql.SQL(' AND ').join(sql.SQL('{}=%s').format(sql.Identifier(k)) for k in group['keys'])
            rows = db.execute(sql.SQL('SELECT to_jsonb(t) r FROM {} t WHERE {}').format(
                sql.Identifier(schema, table), where), [item[k] for k in group['keys']]).fetchall()
            require(len(rows) == 1 and rows[0]['r'] == item, 'Development dependency changed')
    from psycopg.rows import tuple_row
    sys.path.insert(0, str(ROOT / 'backend'))
    from learner_api.ksb_definition_links import assigned_definition_ids
    for item in manifest['operations']:
        if item['table'] == 'ksb' and item['mode'] == 'insert':
            r = item['data']
            if isinstance(r['progress_id'], int):
                require(not db.execute('SELECT 1 FROM "Learner".ksb_learner_progress WHERE progress_id=%s AND (position=%s OR upper(btrim(ksb_code))=%s)', [r['progress_id'], r['position'], r['ksb_code'].strip().upper()]).fetchone(), 'KSB already represented under lock')
                owner = db.execute('SELECT learner_id FROM "Learner".learner_progress_entries WHERE id=%s', [r['progress_id']]).fetchone()['learner_id']
            else:
                owner = item['owner']
            with db.cursor(row_factory=tuple_row) as cur:
                assigned = assigned_definition_ids(cur, [owner], [r])
            require(assigned.get((owner, r['ksb_code'].strip().upper())) == r['standard_ksb_id'], 'Assigned KSB identity changed')


def execute(folder, apply=False):
    manifest = read(folder / 'manifest.private.json')
    operations = validate(manifest)
    checksum = digest(manifest)
    executor_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if apply:
        receipt = read(folder / 'rehearsal.json')
        require(receipt['status'] == 'PASS' and receipt['rollback_verified']
                and receipt['digest'] == checksum, 'Exact successful rehearsal required')
        require(receipt.get('executor_sha256') == executor_hash, 'Executor changed since rehearsal')
    verify_sources(manifest)
    db = dev_writer()
    committed = False
    try:
        require(db.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok'], 'Another recovery owns the writer lock')
        if manifest.get('protected_scopes'):
            from restore_missing_journal_sources import lock_journal_scopes
            lock_journal_scopes(db, sorted({(r['learner_id'],r['report_month']) for r in manifest['protected_scopes']}))
        dependencies = {(g['schema'],g['table']) for g in manifest.get('dev_guards', [])}
        require(all(s in ('Learner','curriculum') for s,t in dependencies), 'Unexpected dependency schema')
        tables = sorted(set((s, t) for s, t, _ in TABLES.values()) | set(PROTECTED) | dependencies
                        | {('Learner', 'learner_monthly_targets'), ('curriculum', 'ksb_standard_definitions'),
                           ('curriculum', 'ksb_standard_versions'), ('curriculum', 'programmes')})
        db.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(
            sql.SQL(',').join(sql.Identifier(*t) for t in tables)))
        print(json.dumps({'stage': 'locked', 'operations': len(operations)}), flush=True)
        verify_dev_guards(db, manifest)
        # Revalidate all closure/transfer exclusions under the same table locks.
        if manifest.get('extra_scope_sources'):
            from restore_approved_extra_reviews import no_credit
            from verified_later_inputs import transfer_state, extra_blocked
            from preview_missing_pending_extras import source_months
            p = connect('production')
            try:
                states = (transfer_state(p), transfer_state(db))
            finally:
                p.close()
            for item in manifest['extra_scope_sources']:
                require(no_credit(db, item['source'], item['owner']), 'Extra credit appeared')
                source = item['source']
                references = [source['id'], 'reflection:' + source['id'], source['activity_id'], source['activity_id'].removeprefix('extra:')]
                require(not db.execute('''SELECT 1 FROM "Learner".learner_progress_entries
                    WHERE learner_id=%s AND (component_ref=ANY(%s) OR legacy_component_ref=ANY(%s)
                    OR source_payload->>'source_reflection_id'=ANY(%s)
                    OR source_payload->>'extra_activity_id'=ANY(%s)) LIMIT 1''',
                    [item['owner'], references, references, references, references]).fetchone(), 'Historical extra credit requires reuse investigation')
                scopes = [{'key': 1, 'learner_id': item['owner'], 'report_month': m}
                          for m in source_months(item['source'])]
                require(not extra_blocked(db, states, item['uuid'], item['source'], scopes),
                        'Reporting month or transfer became protected')
        exclusions = {tag: set() for tag in TABLES}
        for item in operations:
            if item['mode'] == 'update':
                require(selected(db, item['table'], item['before']) == item['before'], 'Update preimage drift')
                exclusions[item['table']].add(key(item['before'], TABLES[item['table']][2]))
            elif not item.get('symbol') and not any(isinstance(v, str) and v.startswith(('$progress:', '$quiz_answer:')) for v in item['data'].values()):
                require(selected(db, item['table'], item['data']) is None, 'Insert already exists')
        before = state(db, exclusions, manifest['owners'])
        profile_before = {r['r']['id']:r['r'] for r in db.execute('SELECT to_jsonb(l) r FROM ONLY "Learner".learners l')}
        save(folder, ('apply' if apply else 'rehearsal') + '-profiles-before.private.json', profile_before)
        print(json.dumps({'stage': 'baseline_fingerprints_verified'}), flush=True)
        duration_after = None
        if manifest.get('duration_exception'):
            from restore_missing_pending_extras import constraints
            ex = manifest['duration_exception']
            require(constraints(db) == ex['before'], 'Duration constraint changed')
            expression = sql.SQL('({}) OR (id={}::uuid AND learner_id={} AND source_reflection_id={}::uuid AND requested_minutes={})').format(sql.SQL(ex['constraint']['expression']), sql.Literal(ex['id']), sql.Literal(ex['owner']), sql.Literal(ex['source']), sql.Literal(ex['minutes']))
            db.execute(sql.SQL('ALTER TABLE "Learner".extra_activities DROP CONSTRAINT {}, ADD CONSTRAINT {} CHECK ({})').format(sql.Identifier(ex['constraint']['conname']), sql.Identifier(ex['constraint']['conname']), expression))
            duration_after = constraints(db)
            require([r for r in duration_after if r['conname'] != ex['constraint']['conname']] == [r for r in ex['before'] if r['conname'] != ex['constraint']['conname']], 'Unrelated constraint changed')
            save(folder, ('apply' if apply else 'rehearsal') + '-duration-constraints.private.json', duration_after)
        symbols, postimages, new_ids = {}, [], []
        db.execute("SELECT set_config('lms.activity_revision_actor',%s,true)", [folder.name])
        for item in operations:
            tag = item['table']
            schema, table, keys = TABLES[tag]
            if item['mode'] == 'insert':
                values = resolve(item['data'], symbols)
                if tag == 'progress' and values.get('entry_order') == '$next_entry_order':
                    values['entry_order'] = db.execute('SELECT coalesce(max(entry_order),0)+1 n FROM "Learner".learner_progress_entries WHERE learner_id=%s', [values['learner_id']]).fetchone()['n']
                if not item.get('symbol'):
                    require(selected(db, tag, values) is None, 'Duplicate insertion')
                fields = sorted(values)
                cols = sql.SQL(',').join(map(sql.Identifier, fields))
                q = sql.SQL('INSERT INTO {} ({}) SELECT {} FROM jsonb_populate_record(NULL::{},%s::jsonb) RETURNING to_jsonb({}) r').format(
                    sql.Identifier(schema, table), cols, cols, sql.Identifier(schema, table), sql.Identifier(table))
                actual = db.execute(q, [Jsonb(values)]).fetchone()['r']
                require(all(actual[k] == v for k, v in values.items()), 'Insert fields changed unexpectedly')
                if item.get('symbol'):
                    require(tag in ('progress','quiz_answers'), 'Unsupported generated identity')
                    symbols[item['symbol']] = actual['id']
                    if tag == 'progress': new_ids.append(actual['id'])
            else:
                changes = resolve(item['changes'], symbols)
                values = {**item['before'], **changes}
                fields = sorted(changes)
                q = sql.SQL('WITH x AS (SELECT * FROM jsonb_populate_record(NULL::{},%s::jsonb)) UPDATE {} t SET {} FROM x WHERE {} RETURNING to_jsonb(t) r').format(
                    sql.Identifier(schema, table), sql.Identifier(schema, table),
                    sql.SQL(',').join(sql.SQL('{}=x.{}').format(sql.Identifier(k), sql.Identifier(k)) for k in fields),
                    sql.SQL(' AND ').join(sql.SQL('t.{}=x.{}').format(sql.Identifier(k), sql.Identifier(k)) for k in keys))
                actual = db.execute(q, [Jsonb(values)]).fetchone()['r']
                require(actual == values, 'Update changed an unapproved field')
            exclusions[tag].add(key(actual, keys))
            postimages.append({'table': tag, 'row': actual, 'before': item.get('before')})
        # Suppress only new historical replay jobs, before they become visible.
        for table in ('shared_reward_outbox', 'shared_reward_saved_progress'):
            db.execute(sql.SQL('DELETE FROM {} WHERE progress_id=ANY(%s)').format(sql.Identifier('Engagement', table)), [new_ids])
        require(state(db, exclusions, manifest['owners']) == before, 'Unrelated protected data changed')
        print(json.dumps({'stage': 'in_transaction_preservation_verified'}), flush=True)
        verify_sources(manifest)
        save(folder, ('apply' if apply else 'rehearsal') + '-postimages.private.json', postimages)
        save(folder, ('apply' if apply else 'rehearsal') + '-protection.json', before)
        if apply:
            db.commit(); committed = True
        else:
            db.rollback()
        print(json.dumps({'stage': 'committed' if apply else 'rolled_back'}), flush=True)
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    check = connect('development')
    try:
        if manifest.get('duration_exception'):
            require(constraints(check) == (duration_after if apply else manifest['duration_exception']['before']), 'Independent duration constraint verification failed')
        for item in postimages:
            expected = item['row'] if apply else item['before']
            require(selected(check, item['table'], item['row']) == expected, 'Independent posttransaction row verification failed')
        independent = state(check, exclusions, manifest['owners'])
        save(folder, ('apply' if apply else 'rehearsal') + '-independent-protection.json', independent)
        different = sorted(k for k in before if before[k] != independent[k])
        if 'Learner.learners' in different:
            profiles = {r['r']['id']:r['r'] for r in check.execute('SELECT to_jsonb(l) r FROM ONLY "Learner".learners l')}
            save(folder, ('apply' if apply else 'rehearsal') + '-profile-differences.private.json',
                 [{'id': i, 'before': profile_before.get(i), 'after': profiles.get(i)}
                  for i in profile_before.keys() | profiles.keys() if profile_before.get(i) != profiles.get(i)])
        operational = {'monthly_targets', 'Engagement.shared_reward_outbox'}
        require(not (set(different) - operational), 'Independent preservation check differs: ' + ', '.join(different))
    finally:
        check.close()
    receipt = {'status': 'PASS', 'digest': checksum, 'committed': committed,
               'executor_sha256': executor_hash,
               'rollback_verified': not apply, 'independent_readback': True,
               'operations': len(operations), 'new_progress': len(new_ids)}
    receipt['external_operational_metadata_changed'] = different
    save(folder, 'commit.json' if apply else 'rehearsal.json', receipt)
    print(json.dumps(receipt), flush=True)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('folder', type=Path); ap.add_argument('--apply', action='store_true')
    args = ap.parse_args()
    try:
        private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
        require(args.folder.resolve().is_relative_to(private), 'Restricted evidence folder required')
        execute(args.folder.resolve(), args.apply)
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'error': type(error).__name__,
                          'guard': str(error) if isinstance(error, RuntimeError) else None,
                          'sqlstate': getattr(error, 'sqlstate', None)}), flush=True)
        raise SystemExit(1)
