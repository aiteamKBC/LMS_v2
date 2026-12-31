"""Feature-only migration acceptance in a verified disposable Docker PostgreSQL.

Never imports deployment settings/.env. Never connects to Production/Development.
Synthetic rows only. Does not execute any unrelated migration.
"""
import ast
import importlib
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

import psycopg

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'docs/frontend-features/per-learner-required-only'
CONTAINER = 'lms-required-only-acceptance-20261230'
TARGET = ('learner_api', '0031_learner_presentation_settings')
container = json.loads(subprocess.check_output(['docker', 'inspect', CONTAINER], text=True))[0]
assert container['Config']['Image'] == 'postgres:18.3-bookworm'
assert container['Config']['Labels'].get('purpose') == 'required-only-migration-acceptance'
assert container['State']['Running']
assert container['Mounts'] == [{'Type': 'tmpfs', 'Source': '', 'Destination': '/var/lib/postgresql',
                               'Mode': '', 'RW': True, 'Propagation': ''}]
bindings = container['NetworkSettings']['Ports']['5432/tcp']
assert len(bindings) == 1 and bindings[0]['HostIp'] == '127.0.0.1'
PORT = int(bindings[0]['HostPort'])
PARAMS = dict(host='127.0.0.1', port=PORT, user='required_only_fixture', password='local-required-only-fixture')
real_connect = socket.socket.connect


def guarded_connect(sock, address):
    if not isinstance(address, tuple) or address[:2] != ('127.0.0.1', PORT):
        raise AssertionError('Only this inspected Docker database endpoint is permitted')
    return real_connect(sock, address)


checks = []


def passed(name):
    checks.append({'check': name, 'result': 'PASS'})
    print('PASS: ' + name, flush=True)


def migration_graph():
    """Read dependency literals only; execute none of the dependency migrations."""
    graph = {}
    for directory in (ROOT / 'backend').glob('*/migrations'):
        for file in directory.glob('[0-9]*.py'):
            tree = ast.parse(file.read_text(encoding='utf-8-sig'))
            cls = next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Migration'), None)
            if cls:
                dep = next((node.value for node in cls.body if isinstance(node, ast.Assign)
                            and any(isinstance(target, ast.Name) and target.id == 'dependencies' for target in node.targets)), None)
                if dep is not None:
                    try:
                        graph[(directory.parent.name, file.stem)] = ast.literal_eval(dep)
                    except (ValueError, TypeError):
                        # Unrelated dynamic migrations are not needed for this closure.
                        continue
    closure = []
    visiting = set()
    def visit(key):
        if key in closure:
            return
        assert key not in visiting, 'Migration dependency cycle'
        assert key in graph, f'Missing static dependency: {key}'
        visiting.add(key)
        for dependency in graph[key]:
            visit(tuple(dependency))
        visiting.remove(key)
        closure.append(key)
    visit(TARGET)
    return closure


def main():
    # Unique inspected container, tmpfs only, one loopback binding, no host files.
    with psycopg.connect(**PARAMS, dbname='required_only_acceptance', autocommit=True) as admin:
        assert admin.execute('SELECT current_database(),current_user').fetchone() == ('required_only_acceptance','required_only_fixture')
        assert admin.execute("SELECT count(*) FROM pg_database WHERE datname='neondb'").fetchone()[0] == 0, 'Use a fresh container; never overwrite a database'
        admin.execute('CREATE DATABASE neondb')
    passed('isolated target verified before any fixture write')
    # The local database name and custom GUC simulate Production's target guard;
    # Docker identity, role, port and mounts prove this is not the remote database.
    raw = psycopg.connect(**PARAMS, dbname='neondb', autocommit=True)
    assert raw.execute('SELECT current_database(),current_user').fetchone() == ('neondb','required_only_fixture')
    local_version = raw.execute('SHOW server_version').fetchone()[0]
    production = json.loads((OUT / 'production-migration-readonly.json').read_text())
    history = [(row['app'],row['name']) for row in production['migration_history']['public']]
    closure = migration_graph()
    pending = [key for key in closure if key not in history]
    assert pending == [TARGET], pending
    passed('Production dependency closure leaves only feature migration 0031 pending')

    raw.execute('CREATE SCHEMA "Learner"; CREATE SCHEMA enrolment; CREATE SCHEMA login')
    raw.execute('CREATE TABLE enrolment."Created_users" (id integer PRIMARY KEY, learner_type text, preserved jsonb)')
    raw.execute('CREATE TABLE login."Login_accounts" (id bigint PRIMARY KEY, preserved jsonb)')
    raw.execute('CREATE TABLE "Learner".reading_workspaces (account_id bigint PRIMARY KEY, notes jsonb)')
    raw.execute('CREATE TABLE "Learner".acceptance_progress (learner_id integer PRIMARY KEY, hours numeric, evidence jsonb)')
    raw.execute('CREATE TABLE public.django_migrations (id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, app varchar(255) NOT NULL, name varchar(255) NOT NULL, applied timestamptz NOT NULL)')
    with raw.cursor() as cur:
        cur.executemany('INSERT INTO public.django_migrations (app,name,applied) VALUES (%s,%s,CURRENT_TIMESTAMP)',history)
    raw.execute("INSERT INTO enrolment.\"Created_users\" SELECT i, CASE WHEN i%2=0 THEN 'commercial' ELSE 'apprenticeship' END, jsonb_build_object('synthetic',i) FROM generate_series(1,734) i")
    raw.execute("INSERT INTO login.\"Login_accounts\" VALUES (9001,'{\"synthetic\":true}')")
    raw.execute("INSERT INTO \"Learner\".reading_workspaces VALUES (9001,'[\"preserve notes\"]')")
    raw.execute("INSERT INTO \"Learner\".acceptance_progress VALUES (1,12.50,'{\"signed\":true}')")

    def snapshot():
        return {table: raw.execute('SELECT to_jsonb(t) FROM '+table+' t ORDER BY 1').fetchall()
                for table in ('enrolment."Created_users"','login."Login_accounts"','"Learner".reading_workspaces','"Learner".acceptance_progress')}
    before = snapshot()
    def history_rows():
        return raw.execute('SELECT app,name,applied FROM public.django_migrations ORDER BY app,name').fetchall()
    history_before = history_rows()
    def absent():
        assert raw.execute("SELECT to_regclass('\"Learner\".presentation_settings')").fetchone()[0] is None
    def unchanged():
        assert snapshot() == before

    sys.path.insert(0,str(ROOT / 'backend'))
    from django.conf import settings
    from django.apps import AppConfig
    app_names = ['quiz_api','coach_api','learner_api','audit_api','manual_audit_api','curriculum_api',
        'engagement_api','enrolment_api','progress_reviews_api','knowledge_base','chat','mobile_comms',
        'integrations','read_models','mcp_api','login','qms_api','studio_knowledge_index']
    config = dict(ENGINE='django.db.backends.postgresql', NAME='neondb', HOST='127.0.0.1', PORT=PORT,
                  USER=PARAMS['user'], PASSWORD=PARAMS['password'], CONN_MAX_AGE=0)
    settings.configure(SECRET_KEY='local-required-only-acceptance', USE_TZ=True,
        INSTALLED_APPS=['django.contrib.auth','django.contrib.contenttypes'] + [AppConfig(name,importlib.import_module(name)) for name in app_names],
        DATABASES={alias:dict(config) for alias in ('default','enrolment')},
        DATABASE_ROUTERS=['learner_api.routers.EnrolmentRouter'],
        CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
    import django
    from django.db.backends.base.base import BaseDatabaseWrapper
    with patch.object(BaseDatabaseWrapper,'ensure_connection',side_effect=AssertionError('No startup database access')):
        django.setup()
    from django.db import connections, transaction
    from django.db.migrations.state import ProjectState
    from django.db.migrations.exceptions import IrreversibleError
    from learner_api.learner_presentation import required_only
    module = importlib.import_module('learner_api.migrations.0031_learner_presentation_settings')
    migration = module.Migration(TARGET[1],TARGET[0])
    connection = connections['default']
    assert [required_only(i) for i in range(1,735)] == [False]*734
    passed('missing table defaults OFF for every one of 734 synthetic canonical learners')

    class SimulatedFailure(Exception):
        pass
    try:
        with transaction.atomic(using='default'):
            with connection.schema_editor() as editor:
                migration.apply(ProjectState(),editor)
            raise SimulatedFailure()
    except SimulatedFailure:
        pass
    absent(); unchanged(); assert history_rows() == history_before
    passed('actual Django migration DDL rolls back atomically on failure')

    with connection.schema_editor() as editor:
        applied_state = migration.apply(ProjectState(),editor)
    assert raw.execute('SELECT count(*) FROM "Learner".presentation_settings').fetchone()[0] == 0
    assert [required_only(i) for i in range(1,735)] == [False]*734
    unchanged(); assert history_rows() == history_before
    passed('actual Django migration creates only an empty default-OFF table; existing data unchanged')

    def contract():
        return (raw.execute("SELECT column_name,data_type,is_nullable,column_default FROM information_schema.columns WHERE table_schema='Learner' AND table_name='presentation_settings' ORDER BY ordinal_position").fetchall(),
                raw.execute("SELECT contype,pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='\"Learner\".presentation_settings'::regclass ORDER BY conname").fetchall())
    migration_contract = contract()
    raw.execute('INSERT INTO "Learner".presentation_settings (enrolment_id,updated_by) VALUES (1,9001)')
    assert required_only(1) is False
    raw.execute('UPDATE "Learner".presentation_settings SET required_activities_only=true WHERE enrolment_id=1')
    assert required_only(1) is True and required_only(2) is False
    passed('database default and per-learner preference persist independently on PostgreSQL')
    invalid_rows = [((2,None,9001),'23502'),((9999,False,9001),'23503'),((2,False,9999),'23503'),((1,False,9001),'23505')]
    for row, state in invalid_rows:
        try:
            raw.execute('INSERT INTO "Learner".presentation_settings (enrolment_id,required_activities_only,updated_by) VALUES (%s,%s,%s)',row)
            raise AssertionError('Invalid row unexpectedly accepted')
        except psycopg.Error as error:
            assert error.sqlstate == state
    passed('NOT NULL, learner FK, administrator FK and unique learner constraints enforced')
    try:
        with connection.schema_editor() as editor:
            migration.unapply(applied_state,editor)
        raise AssertionError('Irreversible migration unexpectedly reversed')
    except IrreversibleError:
        pass
    assert required_only(1) is True
    unchanged()
    passed('Django reverse is intentionally refused and retains saved preferences/data')

    # Fixture-only deletion, explicitly needed to test the exact proposed SQL.
    raw.execute('DROP TABLE "Learner".presentation_settings')
    sql = (ROOT / 'backend/sql/required_only_presentation.production.sql').read_text()
    assert module.SQL in sql
    def run_sql(branch, script=sql, success=True):
        with psycopg.connect(**PARAMS,dbname='neondb',autocommit=True) as test:
            test.execute("SELECT set_config('neon.branch_id',%s,false)",[branch])
            try:
                test.execute(script)
            except psycopg.Error:
                test.execute('ROLLBACK')
                if success:
                    raise
                return
            if not success:
                raise AssertionError('Guard expected to reject this script')
    run_sql('synthetic-wrong-branch',success=False)
    absent(); unchanged(); assert history_rows() == history_before
    passed('exact Production SQL rejects wrong branch without partial changes')
    run_sql('br-lucky-resonance-abhjt0li',sql.replace('COMMIT;','ROLLBACK;'))
    absent(); unchanged(); assert history_rows() == history_before
    passed('proposed SQL transaction ROLLBACK removes table and its feature history entry together')
    run_sql('br-lucky-resonance-abhjt0li')
    assert contract() == migration_contract
    assert raw.execute('SELECT count(*) FROM "Learner".presentation_settings').fetchone()[0] == 0
    after_history = history_rows()
    assert [(row[0],row[1]) for row in after_history if row not in history_before] == [TARGET]
    assert [row for row in after_history if (row[0],row[1]) != TARGET] == history_before
    unchanged()
    assert [required_only(i) for i in range(1,735)] == [False]*734
    passed('exact Production SQL commits schema identical to migration; only 0031 history is added')
    run_sql('br-lucky-resonance-abhjt0li',success=False)
    unchanged(); assert history_rows() == after_history
    passed('reapplication fails closed without overwriting table or duplicating migration history')
    # Validate ON DELETE behavior inside a rolled-back fixture transaction.
    raw.execute('BEGIN')
    raw.execute('INSERT INTO "Learner".presentation_settings (enrolment_id,updated_by) VALUES (3,9001)')
    raw.execute('DELETE FROM enrolment."Created_users" WHERE id=3')
    assert raw.execute('SELECT count(*) FROM "Learner".presentation_settings WHERE enrolment_id=3').fetchone()[0] == 0
    raw.execute('ROLLBACK')
    unchanged()
    passed('learner delete cascade affects only preference rows; fixture transaction restores parents')
    connections.close_all(); raw.close()
    report = dict(result='PASS',checks=checks,local_postgres=local_version,
        production_postgres=production['target']['server_version'],container_id=container['Id'],
        isolation={'loopback_binding':True,'tmpfs_only':True,'synthetic_data_only':True,'deployment_settings_imported':False},
        dependency_order=closure,pending_migrations=pending,executed_migrations=[TARGET],
        automatic_django_reverse='UNSUPPORTED: intentionally irreversible, refusal verified',
        production_writes=0,development_connections=0,sql_contract=repr(migration_contract))
    (OUT / 'postgres-migration-acceptance.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(f'PASS: {len(checks)} checks; no Production/Development writes or unrelated migrations')


if __name__ == '__main__':
    with patch.object(socket.socket,'connect',guarded_connect):
        main()
