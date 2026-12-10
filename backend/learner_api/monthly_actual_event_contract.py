"""Canonical PostgreSQL contract for write-driven Monthly Actual invalidation.

Event identifiers are stable operational identifiers.  Removed physical sources
leave gaps (9 and 15); they must not be reassigned to a different relation.
"""
TARGET = '"Learner".learner_monthly_targets'
PREFIX = 'monthly_actual_event_'
CHANNEL = 'lms_monthly_actuals_changed'
CONTRACT_VERSION = 'la09c-v1'


def direct(field):
    return f"SELECT (c.row->>'{field}')::bigint AS learner_id FROM changed c"


def learner_lookup(field):
    return f'''SELECT l.id AS learner_id FROM changed c JOIN "Learner".learners l
        ON l.{field}::text=c.row->>'{field}' '''


PROGRESS_OWNER = '''SELECT p.learner_id FROM changed c JOIN "Learner".learner_progress_entries p
    ON p.id=(c.row->>'progress_id')::bigint'''

# (stable event id, schema, relation, owner projection, fields affecting the
# Monthly Actual calculation).  None means compare the complete row because the
# native/legacy Free Course layouts deliberately have optional columns.
SPECS = [
    (0, 'Learner', 'learner_progress_entries', direct('learner_id'), '''id learner_id kind module_ref module_title
        component_ref component_title component_type quiz_ref passed reported_time submitted_at declared_completed_at
        started_at time_tracking_source time_tracking_session_ref claimed_seconds verified_seconds expected_otjh
        source_system component_link_source actual_seconds accepted reporting_started_at reporting_ended_at
        reporting_month achieved_score total_score activity_status source_payload feed_kind actual_basis feedback
        group_title reporting_timestamp_label curriculum_component_ref deleted_at kbc_attendance_key
        free_course_ref free_component_ref'''.split()),
    (1, 'Learner', 'learner_monthly_targets', direct('learner_id'),
        'id learner_id programme_id programme_profile_id report_month target_hours month_status updated_at'.split()),
    (2, 'Learner', 'learners', direct('id'),
        'id enrolment_id aptem_id programme_id learner_type standard_ref standard_version'.split()),
    (3, 'Learner', 'learning_reflection_submissions', direct('learner_id'), '''id learner_id learner_kind component_ref
        progress_entry_id status actual_time_hours submitted_at activity_type activity_title module_title
        ksb_codes full_submission'''.split()),
    (4, 'Learner', 'learner_activity_sources', direct('learner_id'), '''id learner_id canonical_progress_id
        source_system source_activity_id completed activity_status source_catalog_activity_id deleted_at'''.split()),
    (5, 'Learner', 'learner_activity_reporting_segments', direct('learner_id'), 'id learner_id progress_id'.split()),
    (6, 'Learner', 'learner_journal_rows', direct('learner_id'),
        'id learner_id progress_id source_id group_id activity_id source_ref month activity_date planned_hours deleted_at'.split()),
    (7, 'Learner', 'learner_activity_documents', direct('learner_id'),
        'id learner_id progress_id display_name content_type deleted_at'.split()),
    # Definition code comes from versioned Skills England reference rows, which
    # have no active application writer. Programme fallback is pinned onto the
    # learner before KSB writes; Event 2 monitors that canonical pair.
    (8, 'Learner', 'ksb_learner_progress', PROGRESS_OWNER,
        'progress_id position standard_ksb_id mapping_status is_excluded'.split()),
    (10, 'Learner', 'learner_progress_historical_components', PROGRESS_OWNER,
        'progress_id historical_component_ref'.split()),
    (11, 'Learner', 'subject_activity_attempts', '''SELECT l.id AS learner_id FROM changed c
        JOIN "Learner".learners l ON l.enrolment_id::text=c.row->>'enrolment_id'
        AND l.aptem_id::text=c.row->>'aptem_id' ''',
        'id enrolment_id aptem_id group_id activity_id definition completed score_percent submitted_at'.split()),
    (12, 'Learner', 'progress_transfer_requests', learner_lookup('enrolment_id'),
        'id enrolment_id status requested_at approved_at records'.split()),
    (13, 'Learner', 'progress_transfer_items', learner_lookup('enrolment_id'),
        'request_id enrolment_id course_ref snapshot'.split()),
    (14, 'Learner', 'learner_monthly_signatures', direct('learner_id') + '''
        UNION SELECT l.id AS learner_id FROM changed c JOIN "Learner".learners l
        ON l.aptem_id::text=c.row->>'source_learner_id' ''',
        'id learner_id source_learner_id report_month review_confirmed signature_data signed_at'.split()),
    (16, 'Learner', 'manual_month_finalization_events', direct('learner_id'),
        'id learner_id report_month event_type'.split()),
    (17, 'Learner', 'source_lms_attendance', learner_lookup('aptem_id'), 'source_key aptem_id'.split()),
    (18, 'curriculum', 'live_session_learner_attendance', direct('learner_profile_id'),
        'id learner_profile_id occurrence_id live_session_id module_catalogue_id attendance_status'.split()),
    (19, 'curriculum', 'live_session_occurrences', '''SELECT r.learner_profile_id AS learner_id FROM changed c
        JOIN curriculum.live_session_learner_attendance r ON r.occurrence_id::text=c.row->>'id' ''',
        'id live_session_id session_number scheduled_start scheduled_end status'.split()),
    (20, 'curriculum', 'live_sessions', '''SELECT r.learner_profile_id AS learner_id FROM changed c
        JOIN curriculum.live_session_learner_attendance r ON r.live_session_id::text=c.row->>'id' ''',
        'id status'.split()),
    (21, 'curriculum', 'modules', '''SELECT r.learner_profile_id AS learner_id FROM changed c
        JOIN curriculum.live_session_learner_attendance r ON r.module_catalogue_id=c.row->>'module_catalogue_id' ''',
        'module_catalogue_id title'.split()),
    (22, 'curriculum', 'components', '''SELECT p.learner_id FROM changed c JOIN "Learner".learner_progress_entries p
        ON p.component_ref=c.row->>'id' OR p.curriculum_component_ref=c.row->>'id'
        UNION SELECT r.learner_profile_id FROM changed c JOIN curriculum.live_session_learner_attendance r
        ON r.module_catalogue_id=c.row->>'module_catalogue_id' ''',
        'id module_catalogue_id type settings_json'.split()),
    (23, 'curriculum', 'source_activities', '''SELECT s.learner_id FROM changed c JOIN "Learner".learner_activity_sources s
        ON s.source_catalog_activity_id::text=c.row->>'id' ''', 'id source_course_id deleted_at'.split()),
    (24, 'curriculum', 'source_courses', '''SELECT s.learner_id FROM changed c
        JOIN curriculum.source_activities a ON a.source_course_id::text=c.row->>'id'
        JOIN "Learner".learner_activity_sources s ON s.source_catalog_activity_id=a.id''',
        'id source_course_ref deleted_at'.split()),
    (25, 'curriculum', 'historical_components', '''SELECT p.learner_id FROM changed c
        JOIN "Learner".learner_progress_historical_components h ON h.historical_component_ref=c.row->>'id'
        JOIN "Learner".learner_progress_entries p ON p.id=h.progress_id''',
        'id source_system source_course_ref source_activity_id historical_only deleted_at'.split()),
    (26, 'curriculum', 'free_courses', '''SELECT p.learner_id FROM changed c
        JOIN "Learner".learner_progress_entries p ON p.module_ref=coalesce(c.row->>'content_ref',c.row->>'id')
        UNION SELECT r.learner_profile_id FROM changed c JOIN curriculum.live_session_learner_attendance r
        ON r.module_catalogue_id=coalesce(c.row->>'content_ref',c.row->>'id')''', None),
    (27, 'curriculum', 'free_course_weeks', '''SELECT r.learner_profile_id AS learner_id FROM changed c
        JOIN curriculum.free_courses f ON f.id::text=c.row->>'course_id'
        JOIN curriculum.live_session_learner_attendance r
        ON r.module_catalogue_id=coalesce(to_jsonb(f)->>'content_ref',f.id::text)''', None),
    (28, 'curriculum', 'free_programme_components', '''SELECT p.learner_id FROM changed c
        JOIN "Learner".learner_progress_entries p
        ON p.component_ref=coalesce(c.row->>'content_ref',c.row->>'id')
          OR p.curriculum_component_ref=coalesce(c.row->>'content_ref',c.row->>'id')
        UNION SELECT r.learner_profile_id FROM changed c
        JOIN curriculum.free_course_weeks w ON w.id::text=c.row->>'free_module_id'
        JOIN curriculum.free_courses f ON f.id=w.course_id
        JOIN curriculum.live_session_learner_attendance r
        ON r.module_catalogue_id=coalesce(to_jsonb(f)->>'content_ref',f.id::text)''', None),
]


def event_definition(event_id, owner_sql, fields):
    values = ','.join(f"'{field}',r.\"{field}\"" for field in fields or ())
    payload = f'jsonb_build_object({values})' if fields else 'to_jsonb(r)'
    project = f'SELECT {payload} AS row FROM {{relation}} r'
    new, old = (project.format(relation=name) for name in ('new_rows', 'old_rows'))
    changes = {'INSERT': new, 'DELETE': old,
               'UPDATE': f'({new} EXCEPT {old}) UNION ({old} EXCEPT {new})'}
    branches = []
    for operation, change in changes.items():
        branches.append(f"""{'IF' if operation == 'INSERT' else 'ELSIF'} TG_OP='{operation}' THEN
            WITH changed AS ({change}), owners AS ({owner_sql})
            SELECT array_agg(DISTINCT learner_id ORDER BY learner_id)
            INTO owner_ids FROM owners WHERE learner_id IS NOT NULL;""")
    return f'''CREATE OR REPLACE FUNCTION "Learner".{PREFIX}{event_id}() RETURNS trigger
        LANGUAGE plpgsql AS $body$
        DECLARE owner_ids bigint[];
        BEGIN {' '.join(branches)} END IF;
            PERFORM "Learner".invalidate_monthly_actuals(owner_ids);
            RETURN NULL;
        END $body$'''


INVALIDATOR_SQL = '''CREATE OR REPLACE FUNCTION "Learner".invalidate_monthly_actuals(owner_ids bigint[])
    RETURNS void LANGUAGE plpgsql AS $body$
    DECLARE offset_index integer;
    BEGIN
        IF coalesce(cardinality(owner_ids),0)=0 THEN RETURN; END IF;
        UPDATE "Learner".learner_monthly_targets t
          SET actual_seconds_total=NULL,actual_updated_at=NULL,actual_summary=NULL
          WHERE t.learner_id=ANY(owner_ids)
            AND t.month_status='open'
            AND NOT EXISTS (SELECT 1 FROM "Learner".learner_monthly_signatures s
                WHERE s.learner_id=t.learner_id AND s.report_month=t.report_month)
            AND NOT EXISTS (SELECT 1 FROM "Learner".learners l
                JOIN "Learner".monthly_audit_signoffs s
                  ON s.learner_id::text=l.aptem_id::text
                WHERE l.id=t.learner_id AND s.report_month=t.report_month)
            AND NOT EXISTS (SELECT 1 FROM "Learner".learners l
                JOIN "Audit".monthly_audit_signoffs s
                  ON s.learner_id::text=l.aptem_id::text
                WHERE l.id=t.learner_id AND s.report_month=t.report_month)
            AND (SELECT e.event_type FROM "Learner".manual_month_finalization_events e
                 WHERE e.learner_id=t.learner_id AND e.report_month=t.report_month
                 ORDER BY e.id DESC LIMIT 1) IS DISTINCT FROM 'finalized';
        FOR offset_index IN 1..cardinality(owner_ids) BY 200 LOOP
            PERFORM pg_notify('lms_monthly_actuals_changed',
                to_json(owner_ids[offset_index:offset_index+199])::text);
        END LOOP;
    END $body$'''


def _expected_values():
    return ','.join(f"({event_id},'{schema}','{table}')"
                    for event_id, schema, table, _owner, _fields in SPECS)


def verification_sql():
    """Return one bounded, exact topology-and-version contract check."""
    return f'''WITH expected_events(event_id,schema_name,table_name) AS (
            VALUES {_expected_values()}
        ), expected_triggers AS (
            SELECT e.*,operation,operation_bit FROM expected_events e
            CROSS JOIN (VALUES ('insert',4),('delete',8),('update',16)) o(operation,operation_bit)
        ), actual_triggers AS (
            SELECT substring(t.tgname from '^monthly_actual_event_([0-9]+)_')::integer AS event_id,
                   substring(t.tgname from '_(insert|update|delete)$') AS operation,
                   tn.nspname AS schema_name,c.relname AS table_name,t.tgenabled,t.tgtype,
                   pn.nspname AS function_schema,p.proname AS function_name
            FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
            JOIN pg_namespace tn ON tn.oid=c.relnamespace
            JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace pn ON pn.oid=p.pronamespace
            WHERE NOT t.tgisinternal
              AND t.tgname ~ '^monthly_actual_event_[0-9]+_(insert|update|delete)$'
        ), actual_functions AS (
            SELECT substring(p.proname from '^monthly_actual_event_([0-9]+)$')::integer AS event_id,
                   obj_description(p.oid,'pg_proc') AS marker
            FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname='Learner' AND p.pronargs=0
              AND p.proname ~ '^monthly_actual_event_[0-9]+$'
        )
        SELECT EXISTS(SELECT 1 FROM pg_attribute
                WHERE attrelid=to_regclass('"Learner".learner_monthly_targets')
                  AND attname='actual_summary' AND NOT attisdropped AND format_type(atttypid,atttypmod)='jsonb')
          AND (SELECT count(*) FROM actual_triggers)={len(SPECS) * 3}
          AND NOT EXISTS (
              SELECT 1 FROM expected_triggers e LEFT JOIN actual_triggers a
                USING(event_id,operation,schema_name,table_name)
              WHERE a.event_id IS NULL OR a.tgenabled<>'O' OR (a.tgtype & 1)<>0
                 OR (a.tgtype & e.operation_bit)=0 OR a.function_schema<>'Learner'
                 OR a.function_name<>'monthly_actual_event_'||e.event_id::text)
          AND (SELECT count(*) FROM actual_functions)={len(SPECS)}
          AND NOT EXISTS (
              SELECT 1 FROM expected_events e LEFT JOIN actual_functions f USING(event_id)
              WHERE f.event_id IS NULL OR f.marker<>'lms-monthly-actual-contract:{CONTRACT_VERSION}:event:'||e.event_id::text)
          AND obj_description(to_regprocedure('"Learner".invalidate_monthly_actuals(bigint[])'),'pg_proc')
              ='lms-monthly-actual-contract:{CONTRACT_VERSION}:invalidator' '''


def contract_available(cursor):
    cursor.execute(verification_sql())
    return bool(cursor.fetchone()[0])


def _require_columns(cursor, relation, columns):
    cursor.execute('''SELECT attname FROM pg_attribute WHERE attrelid=to_regclass(%s)
        AND attnum>0 AND NOT attisdropped''', [relation])
    found = {row[0] for row in cursor.fetchall()}
    if set(columns) - found:
        raise RuntimeError(f'Monthly actual events require the verified {relation} schema')


def install(apps, schema_editor):
    """Install the canonical 27-source/81-trigger contract without touching rows."""
    if schema_editor.connection.vendor != 'postgresql':
        return
    # All values are static contract/catalog identifiers.  Keep this installer
    # usable by the deliberately minimal raw-PostgreSQL acceptance editor.
    quote = lambda value: '"' + value.replace('"', '""') + '"'
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='90s'")
        cursor.execute('SELECT to_regclass(%s)', [TARGET])
        if cursor.fetchone()[0] is None:
            return
        for _event_id, schema, table, _owner_sql, fields in SPECS:
            relation = f'"{schema}".{table}'
            cursor.execute('SELECT relkind FROM pg_class WHERE oid=to_regclass(%s)', [relation])
            if cursor.fetchone() not in [('r',), ('p',)]:
                raise RuntimeError(f'Monthly actual events require the physical {schema}.{table} table')
            _require_columns(cursor, relation, fields or ['id'])
        _require_columns(cursor, '"Learner".learner_monthly_targets',
                         ('learner_id', 'report_month', 'month_status', 'actual_seconds_total', 'actual_updated_at'))
        _require_columns(cursor, '"Learner".monthly_audit_signoffs', ('learner_id', 'report_month'))
        _require_columns(cursor, '"Audit".monthly_audit_signoffs', ('learner_id', 'report_month'))
        cursor.execute('''SELECT format_type(atttypid,atttypmod),attnotnull
            FROM pg_attribute WHERE attrelid=to_regclass(%s)
              AND attname='actual_summary' AND NOT attisdropped''', [TARGET])
        existing = cursor.fetchone()
        if existing is not None and existing != ('jsonb', False):
            raise RuntimeError('Existing monthly actual_summary column has an unexpected definition')
        cursor.execute(f'ALTER TABLE {TARGET} ADD COLUMN IF NOT EXISTS actual_summary jsonb NULL')
        cursor.execute(INVALIDATOR_SQL)
        cursor.execute(f'''COMMENT ON FUNCTION "Learner".invalidate_monthly_actuals(bigint[])
            IS 'lms-monthly-actual-contract:{CONTRACT_VERSION}:invalidator' ''')
        for event_id, schema, table, owner_sql, fields in SPECS:
            cursor.execute(event_definition(event_id, owner_sql, fields))
            cursor.execute(f'''COMMENT ON FUNCTION "Learner".{PREFIX}{event_id}()
                IS 'lms-monthly-actual-contract:{CONTRACT_VERSION}:event:{event_id}' ''')
            relation = f'{quote(schema)}.{quote(table)}'
            for operation in ('INSERT', 'UPDATE', 'DELETE'):
                name = f'{PREFIX}{event_id}_{operation.lower()}'
                cursor.execute(f'DROP TRIGGER IF EXISTS {quote(name)} ON {relation}')
                references = ('OLD TABLE AS old_rows ' if operation != 'INSERT' else '') + (
                    'NEW TABLE AS new_rows' if operation != 'DELETE' else '')
                cursor.execute(f'''CREATE TRIGGER {quote(name)} AFTER {operation} ON {relation}
                    REFERENCING {references} FOR EACH STATEMENT
                    EXECUTE FUNCTION "Learner".{PREFIX}{event_id}()''')
        # Events 9 and 15 belonged to removed physical tables.  Remove only
        # their owned trigger/function names; never reinterpret either ID.
        cursor.execute('''SELECT tn.nspname,c.relname,t.tgname FROM pg_trigger t
            JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace tn ON tn.oid=c.relnamespace
            WHERE NOT t.tgisinternal AND t.tgname ~ '^monthly_actual_event_(9|15)_(insert|update|delete)$' ''')
        for schema, table, name in cursor.fetchall():
            cursor.execute(f'DROP TRIGGER IF EXISTS {quote(name)} ON {quote(schema)}.{quote(table)}')
        cursor.execute('DROP FUNCTION IF EXISTS "Learner".monthly_actual_event_9()')
        cursor.execute('DROP FUNCTION IF EXISTS "Learner".monthly_actual_event_15()')
        if not contract_available(cursor):
            raise RuntimeError('Canonical Monthly Actual trigger contract verification failed')
