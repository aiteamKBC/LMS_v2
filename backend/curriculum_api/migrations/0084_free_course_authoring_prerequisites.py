"""Reconcile authoring prerequisites without rewriting historical placements.

Database-owned tables are not represented by managed Django models. This
migration changes physical objects only; it must not invent ORM state for them.
Existing objects are adopted only after catalog validation. No destructive
reverse: adopted objects may predate this migration and contain live history.
"""
from django.db import migrations
import re

IDEMPOTENCY_TABLE_SQL = r"""
CREATE TABLE curriculum.free_course_authoring_idempotency (
    id bigint GENERATED ALWAYS AS IDENTITY,
    staff_subject_id bigint NOT NULL,
    operation varchar(64) NOT NULL,
    idempotency_key varchar(255) NOT NULL,
    request_sha256 varchar(64) NOT NULL,
    state varchar(16) NOT NULL DEFAULT 'pending',
    course_id varchar(128),
    response_status smallint,
    response_body jsonb,
    response_etag varchar(80),
    response_location text,
    created_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    completed_at timestamptz,
    expires_at timestamptz NOT NULL DEFAULT transaction_timestamp() + interval '30 days',
    CONSTRAINT free_course_authoring_idempotency_pkey PRIMARY KEY (id),
    CONSTRAINT free_course_authoring_idempotency_actor_chk CHECK (staff_subject_id > 0),
    CONSTRAINT free_course_authoring_idempotency_operation_chk CHECK (operation = 'free_course.create.v1'),
    CONSTRAINT free_course_authoring_idempotency_key_chk CHECK (
        idempotency_key ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{7,254}$'
    ),
    CONSTRAINT free_course_authoring_idempotency_hash_chk CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT free_course_authoring_idempotency_state_chk CHECK (state IN ('pending', 'completed')),
    CONSTRAINT free_course_authoring_idempotency_expiry_chk CHECK (expires_at = created_at + interval '30 days'),
    CONSTRAINT free_course_authoring_idempotency_response_shape_chk CHECK (
        (state = 'pending' AND course_id IS NULL AND response_status IS NULL
         AND response_body IS NULL AND response_etag IS NULL
         AND response_location IS NULL AND completed_at IS NULL)
        OR
        (state = 'completed' AND course_id IS NOT NULL AND btrim(course_id) <> ''
         AND response_status = 201 AND response_body IS NOT NULL
         AND jsonb_typeof(response_body) = 'object'
         AND response_etag IS NOT NULL AND btrim(response_etag) <> ''
         AND response_location IS NOT NULL AND btrim(response_location) <> ''
         AND completed_at IS NOT NULL AND completed_at >= created_at)
    ),
    CONSTRAINT free_course_authoring_idempotency_actor_operation_key_uniq
        UNIQUE (staff_subject_id, operation, idempotency_key)
);
"""

ACCESS_EXPRESSION = """"Access_extra" IS NULL OR btrim("Access_extra") = '' OR
string_to_array(replace(lower(btrim("Access_extra")), ' ', ''), ',')
<@ ARRAY['support','enrolment','curriculum','coach','tutor','record-monitor',
'advanced-admin','super-admin','free-course-authoring']::text[]"""
ACTIVE_EXPRESSION = 'CASE WHEN deleted_at IS NULL THEN display_order ELSE NULL::integer END'


def _normalized(value):
    return re.sub(r'\s+', ' ', value or '').strip()


def _fail(label):
    raise RuntimeError('0084 schema mismatch: ' + label + '; preserve data and reconcile explicitly.')


def _column(cursor, table, name):
    cursor.execute("""SELECT format_type(a.atttypid,a.atttypmod),a.attnotnull,
        a.attgenerated,a.attidentity,pg_get_expr(d.adbin,d.adrelid)
        FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid=to_regclass(%s) AND a.attname=%s AND a.attnum>0 AND NOT a.attisdropped""",[table,name])
    return cursor.fetchone()


def _constraint(cursor, table, name):
    cursor.execute("""SELECT pg_get_constraintdef(c.oid),c.convalidated,
        coalesce(i.indisvalid,true),coalesce(i.indisready,true)
        FROM pg_constraint c LEFT JOIN pg_index i ON i.indexrelid=c.conindid
        WHERE c.conrelid=to_regclass(%s) AND c.conname=%s""",[table,name])
    return cursor.fetchone()


def _ensure_constraint(cursor, table, name, definition):
    found = _constraint(cursor,table,name)
    expected = (_normalized(definition),True,True,True)
    if found:
        if (_normalized(found[0]),*found[1:]) != expected:
            _fail(table+'.'+name)
        return
    cursor.execute(f'ALTER TABLE {table} ADD CONSTRAINT {name} {definition}')
    found = _constraint(cursor,table,name)
    if not found or (_normalized(found[0]),*found[1:]) != expected:
        _fail(table+'.'+name)


def _ensure_index(cursor, table, name, columns, predicate, unique=False):
    cursor.execute('SELECT to_regclass(%s)', ['curriculum.'+name])
    exists = cursor.fetchone()[0]
    expected = f"CREATE {'UNIQUE ' if unique else ''}INDEX {name} ON {table} USING btree ({columns}) WHERE ({predicate})"
    if exists:
        cursor.execute("""SELECT pg_get_indexdef(i.indexrelid),i.indisvalid,i.indisready,
            i.indrelid=to_regclass(%s) FROM pg_index i WHERE i.indexrelid=to_regclass(%s)""",
            [table,'curriculum.'+name])
        row=cursor.fetchone()
        if not row or (_normalized(row[0]),*row[1:]) != (_normalized(expected),True,True,True):
            _fail('curriculum.'+name)
        return
    cursor.execute(expected)


def _identifier_column(cursor, table, name):
    row=_column(cursor,table,name)
    if row is None:
        cursor.execute(f'ALTER TABLE {table} ADD COLUMN {name} varchar(128)')
        row=_column(cursor,table,name)
    # Explicit compatibility policy: unbounded varchar is retained, never
    # narrowed or truncated. Both forms support the existing text identifiers.
    if row[0] not in ('character varying','character varying(128)') or row[1:] != (False,'','',None):
        _fail(table+'.'+name+' (expected nullable varchar(128) or unbounded varchar, no default)')


def _columns(cursor, table):
    cursor.execute("""SELECT a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,
        a.attgenerated,a.attidentity,pg_get_expr(d.adbin,d.adrelid),a.attcollation
        FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid=to_regclass(%s) AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum""",[table])
    return cursor.fetchall()


def _identity_sequence(cursor, table):
    cursor.execute("""SELECT seqtypid,seqstart,seqincrement,seqmax,seqmin,seqcache,seqcycle
        FROM pg_sequence WHERE seqrelid=pg_get_serial_sequence(%s,'id')::regclass""",[table])
    return cursor.fetchone()


def _constraints(cursor, table):
    cursor.execute("""SELECT c.conname,pg_get_constraintdef(c.oid),c.convalidated,
        coalesce(i.indisvalid,true),coalesce(i.indisready,true)
        FROM pg_constraint c LEFT JOIN pg_index i ON i.indexrelid=c.conindid
        WHERE c.conrelid=to_regclass(%s) AND c.contype IN ('p','u','c','f','x') ORDER BY c.conname""",[table])
    return cursor.fetchall()


def install(apps, schema_editor):
    db=schema_editor.connection
    if db.vendor!='postgresql' or db.alias!='default' or not db.in_atomic_block:
        raise RuntimeError('0084 requires an atomic PostgreSQL default-schema migration.')
    with db.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        # Stable catalog deparsing independent of the caller's search_path.
        cursor.execute('SET LOCAL search_path=pg_catalog,public')
        # PostgreSQL parses expected CHECK/default expressions itself. These
        # empty transaction-local tables avoid ad-hoc SQL expression rewriting.
        cursor.execute('CREATE TEMP TABLE _q84_order (display_order integer, deleted_at timestamptz, '
                       f'active_display_order integer GENERATED ALWAYS AS ({ACTIVE_EXPRESSION}) STORED) ON COMMIT DROP')
        expected_active=_column(cursor,'pg_temp._q84_order','active_display_order')
        access_column=_column(cursor,'enrolment."Staff_users"','Access_extra')
        if not access_column or not (access_column[0]=='text' or access_column[0].startswith('character varying')):
            _fail('Staff_users.Access_extra type')
        cursor.execute(f'CREATE TEMP TABLE _q84_access ("Access_extra" {access_column[0]}, '
                       f'CONSTRAINT staff_users_access_extra_check CHECK ({ACCESS_EXPRESSION})) ON COMMIT DROP')
        expected_access=_constraint(cursor,'pg_temp._q84_access','staff_users_access_extra_check')
        name='staff_users_access_extra_check'
        existing=_constraint(cursor,'enrolment."Staff_users"',name)
        if existing and not existing[0].startswith('CHECK '):
            _fail('Staff_users.'+name)
        cursor.execute(f'SELECT count(*) FROM enrolment."Staff_users" WHERE NOT ({ACCESS_EXPRESSION})')
        if cursor.fetchone()[0]:
            _fail('existing staff access values outside approved policy')
        if existing != expected_access:
            if existing:
                cursor.execute(f'ALTER TABLE enrolment."Staff_users" DROP CONSTRAINT {name}')
            cursor.execute(f'ALTER TABLE enrolment."Staff_users" ADD CONSTRAINT {name} CHECK ({ACCESS_EXPRESSION})')
        for table,parent,name in (
            ('free_course_weeks','course_id','free_course_weeks_course_display_order_uniq'),
            ('free_programme_components','free_module_id','free_components_week_display_order_uniq')):
            qualified='curriculum.'+table
            # Never replace a different generation rule or rename/reorder rows.
            for column,typ in [('display_order','integer'),('deleted_at','timestamp with time zone')]:
                row=_column(cursor,qualified,column)
                if not row or row[0]!=typ:
                    _fail(qualified+'.'+column)
            active=_column(cursor,qualified,'active_display_order')
            if active is None:
                cursor.execute(f'ALTER TABLE {qualified} ADD COLUMN active_display_order integer '
                               f'GENERATED ALWAYS AS ({ACTIVE_EXPRESSION}) STORED')
                active=_column(cursor,qualified,'active_display_order')
            if active != expected_active:
                _fail(qualified+'.active_display_order')
            _ensure_constraint(cursor,qualified,name,
                               f'UNIQUE ({parent}, active_display_order) DEFERRABLE INITIALLY DEFERRED')
        _ensure_constraint(cursor,'curriculum.free_courses','free_courses_display_order_uniq',
                           'UNIQUE (display_order) DEFERRABLE INITIALLY DEFERRED')
        for table,column in [('quizzes','free_course_week_id'),('quiz_course_links','free_course_id'),('quiz_course_links','free_course_week_id')]:
            _identifier_column(cursor,'curriculum.'+table,column)
        for table,name,column,target in (
            ('quizzes','quizzes_free_course_week_fk','free_course_week_id','free_course_weeks'),
            ('quiz_course_links','quiz_links_free_course_fk','free_course_id','free_courses'),
            ('quiz_course_links','quiz_links_free_week_fk','free_course_week_id','free_course_weeks')):
            _ensure_constraint(cursor,'curriculum.'+table,name,
                f'FOREIGN KEY ({column}) REFERENCES curriculum.{target}(id) ON UPDATE RESTRICT ON DELETE RESTRICT')
        _ensure_index(cursor,'curriculum.quiz_course_links','quiz_course_links_canonical_quiz_uniq',
                      'quiz_id','(free_course_id IS NOT NULL) OR (free_course_week_id IS NOT NULL)',True)
        _ensure_index(cursor,'curriculum.quizzes','quizzes_free_course_week_idx',
                      'free_course_week_id, id','free_course_week_id IS NOT NULL')
        cursor.execute(IDEMPOTENCY_TABLE_SQL.replace('CREATE TABLE curriculum.free_course_authoring_idempotency',
            'CREATE TEMP TABLE _q84_idempotency').strip().rstrip(';')+' ON COMMIT DROP')
        table='curriculum.free_course_authoring_idempotency'
        cursor.execute('SELECT to_regclass(%s)',[table])
        if cursor.fetchone()[0] is None:
            cursor.execute(IDEMPOTENCY_TABLE_SQL)
        cursor.execute('SELECT relkind FROM pg_class WHERE oid=to_regclass(%s)',[table])
        if cursor.fetchone() != ('r',) or _columns(cursor,table)!=_columns(cursor,'pg_temp._q84_idempotency'):
            _fail(table+' columns/identity/defaults')
        if _constraints(cursor,table)!=_constraints(cursor,'pg_temp._q84_idempotency'):
            _fail(table+' constraints')
        if _identity_sequence(cursor,table)!=_identity_sequence(cursor,'pg_temp._q84_idempotency'):
            _fail(table+' identity sequence definition')
        _ensure_index(cursor,table,'free_course_authoring_idempotency_expiry_idx',
                      'expires_at, id',"(state)::text = 'completed'::text")
        cursor.execute('DROP TABLE pg_temp._q84_order, pg_temp._q84_access, pg_temp._q84_idempotency')


class Migration(migrations.Migration):
    atomic=True
    dependencies=[('curriculum_api','0083_merge_web_points_qr_attendance'),
                  ('learner_api','0025_legacy_quiz_retake_grants')]
    # Physical externally-owned tables only; no managed ORM model state to alter.
    # No reverse drops: adopted objects/history must survive application rollback.
    operations=[migrations.RunPython(install)]
