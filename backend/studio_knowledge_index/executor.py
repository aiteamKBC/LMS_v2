"""Operator-only ownership of one derived migration; no application services.

MigrationExecutor owns dependency resolution, atomic DDL and history recording.
Unlike the general migrate command this path does not emit post_migrate at all.
It does not disconnect signals, fake history, or alter Django internals.
"""
import hashlib
import importlib
import json
from pathlib import Path

from django.apps import apps
from django.db import transaction
from django.db.migrations.executor import MigrationExecutor

TARGET = ('studio_knowledge_index', '0001_initial')
BRANCH = 'br-raspy-sky-abvs8lq9'
HOST = 'ep-odd-grass-ab4t9q2o.eu-west-2.aws.neon.tech'
SQL_SHA256 = '2a1c005430bf9e45abfcfb00822a497520ae789870ca38e2eed429cff28c8cf6'
SCHEMA_HASHES = {
    'columns': '2b5c7dae877c3702d9ae645f40c834ea84cea9a323f18e06d54f9716bc87499d',
    'constraints': 'ea7d5b44738ae2fbc67f7da660c86f7de1e6a44ec3b38ee7151cd1fc158e76fa',
    'indexes': 'b0557db0d85bcf8d86a7c68c584dac7aa90e552630d35cccfd440297131d66a0',
    'functions': '44f593ffbce65d91bd4d6ba6daf681138fde0628a3cb4e8193d006efe54c8d4f',
    'triggers': '9ab45798f80a76340c5558bdead996e7ff1335d85bac8185f7b57f4c818f552f',
}


def rows(db, sql, params=None):
    with db.cursor() as cursor:
        cursor.execute(sql, params)
        names = [c[0] for c in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()


def schema_snapshot(db):
    return dict(
        columns=rows(db, '''SELECT c.relname AS table_name,a.attnum AS ordinal,a.attname AS column_name,
          format_type(a.atttypid,a.atttypmod) AS data_type,a.attnotnull AS not_null,a.attgenerated AS generated,
          pg_get_expr(d.adbin,d.adrelid) AS default_or_expression FROM pg_attribute a
          JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
          LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
          WHERE n.nspname='studio_knowledge' AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname,a.attnum'''),
        constraints=rows(db, '''SELECT c.relname AS table_name,x.conname AS name,pg_get_constraintdef(x.oid) AS definition
          FROM pg_constraint x JOIN pg_class c ON c.oid=x.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='studio_knowledge' ORDER BY c.relname,x.conname'''),
        indexes=rows(db, "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='studio_knowledge' ORDER BY tablename,indexname"),
        functions=rows(db, "SELECT proname,pg_get_functiondef(p.oid) AS definition FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='studio_knowledge' ORDER BY proname"),
        triggers=rows(db, '''SELECT c.relname AS table_name,t.tgname,pg_get_triggerdef(t.oid) AS definition
          FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='studio_knowledge' AND NOT t.tgisinternal ORDER BY c.relname,t.tgname'''))


def metadata_snapshot(db):
    result = {}
    for model_name in ('contenttypes.ContentType', 'auth.Permission'):
        model = apps.get_model(model_name)
        table = db.ops.quote_name(model._meta.db_table)
        result[model_name] = digest(rows(db, f'SELECT * FROM {table} ORDER BY id'))
    result['coach_functions'] = digest(rows(db, '''SELECT p.oid,pg_get_functiondef(p.oid) AS definition
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='Coach' AND p.prokind IN ('f','p') ORDER BY p.oid'''))
    result['canonical_columns'] = digest(rows(db, '''SELECT n.nspname,c.relname,a.attnum,a.attname,
        a.atttypid,a.atttypmod,a.attnotnull,pg_get_expr(d.adbin,d.adrelid) AS default_expression
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE n.nspname IN ('curriculum','Learner','Coach') AND c.relkind IN ('r','p')
        AND a.attnum>0 AND NOT a.attisdropped ORDER BY n.nspname,c.relname,a.attnum'''))
    result['canonical_triggers'] = digest(rows(db, '''SELECT t.oid,pg_get_triggerdef(t.oid) AS definition
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname IN ('curriculum','Learner','Coach') AND NOT t.tgisinternal ORDER BY t.oid'''))
    return result


def execute(db, *, development, reverse=False, plan_only=False):
    if db.alias != 'default' or db.vendor != 'postgresql':
        raise RuntimeError('Only the default PostgreSQL alias is permitted')
    cfg = db.settings_dict
    if development:
        if cfg.get('HOST') != HOST or cfg.get('NAME') != 'neondb' or reverse:
            raise RuntimeError('Development execution is forward-only on the approved direct endpoint')
    elif cfg.get('HOST') != '127.0.0.1' or not cfg.get('NAME', '').startswith('studio_rag_'):
        raise RuntimeError('Rehearsal requires the guarded disposable runner')
    identity = rows(db, "SELECT current_database() AS database,current_setting('neon.branch_id',true) AS branch")[0]
    if identity != {'database': cfg['NAME'], 'branch': BRANCH if development else None}:
        raise RuntimeError('Database identity mismatch')
    migration = importlib.import_module('studio_knowledge_index.migrations.0001_initial')
    if hashlib.sha256(Path(migration.__file__).with_suffix('.sql').read_bytes()).hexdigest() != SQL_SHA256:
        raise RuntimeError('Reviewed migration SQL changed')
    app = apps.get_app_config(TARGET[0])
    if app.models_module is not None or list(app.get_models()):
        raise RuntimeError('Migration-only app must have no content types or permissions')
    target = (TARGET[0], None) if reverse else TARGET
    with transaction.atomic(using=db.alias):
        with db.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout='3s'")
            cursor.execute("SET LOCAL statement_timeout='120s'")
            cursor.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('studio_knowledge_index:0001',0))")
            if not cursor.fetchone()[0]:
                raise RuntimeError('Concurrent migration execution detected')
        executor = MigrationExecutor(db)
        executor.loader.check_consistent_history(db)
        if executor.loader.detect_conflicts():
            raise RuntimeError('Migration graph conflicts')
        plan = executor.migration_plan([target])
        if [(m.app_label, m.name, backwards) for m, backwards in plan] != [(*TARGET, reverse)]:
            raise RuntimeError('Expected exactly one migration; empty or expanded plans require review')
        before_state = executor.loader.project_state(migration.Migration.dependencies)
        after_state = plan[0][0].mutate_state(before_state)
        if before_state.models != after_state.models:
            raise RuntimeError('Unexpected Django model-state changes')
        if not reverse:
            migration.preflight(None, type('Editor', (), {'connection': db})())
        if plan_only:
            return {'plan': ['studio_knowledge_index.0001_initial'], 'reverse': reverse, 'executed': False}
        # Fail immediately on a busy canonical parent instead of queueing writers.
        with db.cursor() as cursor:
            cursor.execute('LOCK TABLE curriculum.modules,curriculum.weeks,curriculum.components IN SHARE ROW EXCLUSIVE MODE NOWAIT')
        before_metadata = metadata_snapshot(db)
        before_history = set(executor.recorder.applied_migrations())
        executor.migrate([target], plan=plan)
        after_executor = MigrationExecutor(db)
        after_executor.loader.check_consistent_history(db)
        expected_history = before_history - {TARGET} if reverse else before_history | {TARGET}
        if set(after_executor.recorder.applied_migrations()) != expected_history:
            raise RuntimeError('Unexpected migration history change')
        if metadata_snapshot(db) != before_metadata:
            raise RuntimeError('Unrelated schema, Coach, content-type or permission changes')
        snapshot = schema_snapshot(db)
        if reverse:
            if rows(db, "SELECT to_regnamespace('studio_knowledge') AS name")[0]['name'] is not None:
                raise RuntimeError('Derived schema remains after reverse')
        elif {k: digest(v) for k, v in snapshot.items()} != SCHEMA_HASHES:
            raise RuntimeError('Derived schema differs from reviewed schema; transaction rolled back')
        return {'executed': True, 'reverse': reverse, 'migration': '.'.join(TARGET),
                'schema_counts': {k: len(v) for k,v in snapshot.items()},
                'metadata_unchanged': before_metadata, 'history_delta': 1,
                'post_migrate_emitted': False, 'sql_sha256': SQL_SHA256, 'identity': identity}
