"""Independent migration rehearsal through the guarded disposable runner only.

The partial canonical fixture and synthetic history model the recorded Dev
baseline. They are not instructions to fake or rebuild any shared database.
No historical credit or Coach migration is executed.
"""
import hashlib
import importlib
import json
from collections import defaultdict
from pathlib import Path
import time
from django.conf import settings
from django.db import connection, transaction, DatabaseError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from learner_api.studio_ai.knowledge.store import Store
from studio_knowledge_index.executor import execute as execute_owned_migration

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'docs/frontend-features/studio-ai/hybrid-rag'
TARGET = ('studio_knowledge_index','0001_initial')


def schema_snapshot():
    store=Store(using='default')
    return dict(
        columns=store.rows('''SELECT c.relname AS table_name,a.attnum AS ordinal,a.attname AS column_name,
          format_type(a.atttypid,a.atttypmod) AS data_type,a.attnotnull AS not_null,a.attgenerated AS generated,
          pg_get_expr(d.adbin,d.adrelid) AS default_or_expression FROM pg_attribute a
          JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
          LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
          WHERE n.nspname='studio_knowledge' AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname,a.attnum'''),
        constraints=store.rows('''SELECT c.relname AS table_name,x.conname AS name,pg_get_constraintdef(x.oid) AS definition
          FROM pg_constraint x JOIN pg_class c ON c.oid=x.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='studio_knowledge' ORDER BY c.relname,x.conname'''),
        indexes=store.rows("SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='studio_knowledge' ORDER BY tablename,indexname"),
        functions=store.rows("SELECT proname,pg_get_functiondef(p.oid) AS definition FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='studio_knowledge' ORDER BY proname"),
        triggers=store.rows('''SELECT c.relname AS table_name,t.tgname,pg_get_triggerdef(t.oid) AS definition
          FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='studio_knowledge' AND NOT t.tgisinternal ORDER BY c.relname,t.tgname'''))


def review():
    assert connection.settings_dict['HOST']=='127.0.0.1'
    assert connection.settings_dict['NAME'].startswith('studio_rag_')
    assert not settings.STUDIO_KNOWLEDGE_ALLOW_PAID
    evidence=json.loads((OUT/'prerequisite-neon-columns.json').read_text())['rows'][0]['evidence']
    history=json.loads((OUT/'prerequisite-migration-history.json').read_text())
    catalog=json.loads((OUT/'prerequisite-neon-evidence.json').read_text())['rows'][0]['evidence']
    migration=importlib.import_module('studio_knowledge_index.migrations.0001_initial')
    assert hashlib.sha256(Path(migration.__file__).with_suffix('.sql').read_bytes()).hexdigest()=='2a1c005430bf9e45abfcfb00822a497520ae789870ca38e2eed429cff28c8cf6'
    old_review=json.loads((OUT/'prerequisite-rehearsal.json').read_text())
    for item in old_review['graph']:
        if item['name'].startswith(('0044','0045','0046','0047')):
            assert hashlib.sha256((ROOT/'backend/learner_api/migrations'/f"{item['name']}.py").read_bytes()).hexdigest()==item['sha256']
    fixture=[f'CREATE SCHEMA "{schema}"' for schema in ('curriculum','Learner','Coach')]
    tables=defaultdict(list)
    for col in evidence['columns']:
        typ='text[]' if col['udt']=='_text' else col['udt']
        tables[(col['schema'],col['table'])].append(f'"{col["column"]}" {typ}')
    for (schema,table),columns in tables.items():
        fixture.append(f'CREATE TABLE "{schema}"."{table}" ('+', '.join(columns)+')')
    fixture.append('CREATE TABLE curriculum.web_week_points (week_id text PRIMARY KEY,module_id text,points_json text,revision int4,updated_by int8,updated_at timestamptz)')
    for key in evidence['keys']:
        fixture.append(f'ALTER TABLE "{key["schema"]}"."{key["table"]}" ADD CONSTRAINT "{key["name"]}" {key["definition"]}')
    fixture.append('CREATE FUNCTION "Coach".invalidate_chart_inputs(bigint[]) RETURNS void LANGUAGE plpgsql AS $$ BEGIN RETURN; END $$')
    fixture.append(evidence['component_function'])
    fixture.extend(evidence['component_triggers'])
    fixture.extend(i['definition'] for i in catalog['indexes'])
    with connection.cursor() as cursor:
        for sql in fixture:cursor.execute(sql)
        cursor.execute("INSERT INTO curriculum.modules(module_catalogue_id,title,status) VALUES('canonical-sentinel','Preserved','active')")
    from django.apps import apps
    from django.db.models.signals import post_migrate
    content_type = apps.get_model('contenttypes.ContentType')
    permission = apps.get_model('auth.Permission')
    with connection.schema_editor() as editor:
        editor.create_model(content_type)
        editor.create_model(permission)
    ct = content_type.objects.using('default').create(app_label='preserved', model='sentinel')
    permission.objects.using('default').create(name='Preserved permission', codename='view_sentinel', content_type_id=ct.id)
    metadata_before = (list(content_type.objects.using('default').values()), list(permission.objects.using('default').values()))
    signals = []
    def observed(sender, **kwargs): signals.append(sender.label)
    post_migrate.connect(observed, weak=False, dispatch_uid='studio-executor-rehearsal')
    store=Store(using='default')
    def canonical_snapshot():
        return dict(module=store.rows("SELECT module_catalogue_id,title,status FROM curriculum.modules"),
            coach=store.rows("SELECT pg_get_functiondef(p.oid) AS definition FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='Coach' ORDER BY proname"),
            triggers=store.rows("SELECT pg_get_triggerdef(oid) AS definition FROM pg_trigger WHERE tgrelid='curriculum.components'::regclass AND NOT tgisinternal ORDER BY tgname"),
            adopted_index=store.one('''SELECT c.oid,pg_get_indexdef(c.oid) AS definition FROM pg_class c
              JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='Learner' AND c.relname='chart_owner_curriculum_component_ref_idx' '''),
            credits=store.one('''SELECT to_regclass('"Learner".free_course_credits')::text AS relation'''))
    canonical_before=canonical_snapshot()
    recorder=MigrationRecorder(connection);recorder.ensure_schema()
    for row in history:recorder.record_applied(row['app'],row['name'])
    recorded_before=set(recorder.applied_migrations())
    result={'scope':'Independent graph/DDL against partial synthetic canonical fixture; no deployment settings or shared database',
            'checks':[],'target':TARGET,'sql_sha256':hashlib.sha256(Path(migration.__file__).with_suffix('.sql').read_bytes()).hexdigest()}
    executor=MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    assert not executor.loader.detect_conflicts()
    assert ('learner_api','0048_studio_knowledge') not in executor.loader.disk_migrations
    plan=executor.migration_plan([TARGET])
    assert [(m.app_label,m.name,b) for m,b in plan]==[(*TARGET,False)]
    result['checks'].append('Only new app 0001 is planned; no conflicts, old draft node or credit/Coach migrations')
    before=executor.loader.project_state(migration.Migration.dependencies)
    after=plan[0][0].mutate_state(before)
    assert before.models==after.models and before.real_apps==after.real_apps
    result['checks'].append('No model/business state changes; reviewed SQL and 0044–0047 hashes unchanged')

    def reject(mutator,message):
        with transaction.atomic():
            mutator()
            namespace_before=store.one("SELECT to_regnamespace('studio_knowledge')::text AS name")
            try:execute_owned_migration(connection, development=False)
            except (RuntimeError,DatabaseError) as exc:assert message in str(exc).lower(),str(exc)
            else:raise AssertionError('Invalid prerequisite unexpectedly accepted')
            assert namespace_before==store.one("SELECT to_regnamespace('studio_knowledge')::text AS name")
            assert TARGET not in recorder.applied_migrations()
            transaction.set_rollback(True)
        assert set(recorder.applied_migrations())==recorded_before
    reject(lambda:store.rows('ALTER TABLE curriculum.web_week_points RENAME COLUMN revision TO missing_revision'),'missing canonical')
    reject(lambda:store.rows('DROP EXTENSION vector'),'pgvector')
    reject(lambda:recorder.record_applied('learner_api','0048_studio_knowledge'),'retired draft')
    reject(lambda:store.rows('CREATE SCHEMA studio_knowledge'),'already exists')
    def remove_week_key():
        with connection.cursor() as cursor:
            cursor.execute("SELECT conname FROM pg_constraint WHERE conrelid='curriculum.weeks'::regclass AND contype='u'")
            for (name,) in cursor.fetchall():cursor.execute('ALTER TABLE curriculum.weeks DROP CONSTRAINT '+connection.ops.quote_name(name))
    reject(remove_week_key,'unique constraint')
    result['checks'].append('Missing Point column, pgvector, FK unique key, retired history and existing schema all fail without partial installation')
    executor=MigrationExecutor(connection)
    assert execute_owned_migration(connection, development=False, plan_only=True)['executed'] is False
    started=time.perf_counter();result['executor_forward']=execute_owned_migration(connection, development=False);result['apply_ms']=(time.perf_counter()-started)*1000
    assert set(recorder.applied_migrations())==recorded_before|{TARGET}
    assert canonical_before==canonical_snapshot()
    result['checks'].append('Forward applies one history entry; canonical rows, Coach function/triggers/index and absent credits preserved')
    baseline=json.loads((OUT/'implementation-schema.json').read_text())
    actual=schema_snapshot()
    for key,value in actual.items():assert value==baseline[key],f'Schema mismatch: {key}'
    result['schema_counts']={k:len(v) for k,v in actual.items()}
    result['tables']=len({r['table_name'] for r in actual['columns']})
    assert result['tables']==9 and len(actual['columns'])==106 and len(actual['indexes'])==33
    result['checks'].append('Exact equivalence to reviewed columns, constraints, indexes, function bodies and triggers')
    executor=MigrationExecutor(connection);executor.loader.check_consistent_history(connection)
    assert executor.migration_plan([TARGET])==[]
    try: execute_owned_migration(connection, development=False)
    except RuntimeError as exc: assert 'exactly one migration' in str(exc)
    else: raise AssertionError('An empty execution plan must require review')
    result['checks'].append('Repeated forward target has an empty plan and consistent history')
    reverse=executor.migration_plan([(TARGET[0],None)])
    assert [(m.app_label,m.name,b) for m,b in reverse]==[(*TARGET,True)]
    execute_owned_migration(connection, development=False, reverse=True)
    assert store.one("SELECT to_regnamespace('studio_knowledge') AS namespace")['namespace'] is None
    assert set(recorder.applied_migrations())==recorded_before and canonical_before==canonical_snapshot()
    result['checks'].append('Rollback removes only RAG schema/history; adopted index, Coach and canonical rows preserved')
    execute_owned_migration(connection, development=False)
    executor=MigrationExecutor(connection);executor.loader.check_consistent_history(connection)
    assert schema_snapshot()==actual and canonical_snapshot()==canonical_before
    assert set(recorder.applied_migrations())==recorded_before|{TARGET}
    result['checks'].append('Reapply restores the identical schema; 0044–0047 remain unrecorded')
    assert metadata_before == (list(content_type.objects.using('default').values()), list(permission.objects.using('default').values()))
    assert signals == []
    post_migrate.disconnect(dispatch_uid='studio-executor-rehearsal')
    result['checks'].append('Exact production executor preserves unrelated content types and permissions; no post_migrate emitted or globally disabled')
    (OUT/'executor-migration-rehearsal.json').write_text(json.dumps(result,indent=2,default=str),encoding='utf-8')
    print(json.dumps(result,indent=2,default=str))
