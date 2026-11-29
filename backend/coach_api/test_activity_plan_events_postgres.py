"""Real committed notifications and scoped invalidation in a disposable DB."""
import importlib
import json
import os
from pathlib import Path
import unittest

import psycopg
from psycopg import sql
from learner_api import test_legacy_actual_links_postgres as guard

migration = importlib.import_module('coach_api.migrations.0042_activity_plan_database_events')


@unittest.skipUnless(os.environ.get('RUN_LEGACY_ACTUAL_LINK_TESTS') == '1', 'verified local PostgreSQL required')
class ActivityPlanEventsPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        guard.LegacyActualLinksPostgresTests.setUpClass.__func__(cls)
        config = json.loads(Path(os.environ['LEGACY_ACTUAL_LINK_TEST_CONNECTION_FILE']).read_text())
        cls.listen = psycopg.connect(**{k: config[k] for k in ('host', 'port', 'dbname', 'user', 'password')}, autocommit=True)
        cls.listen.execute(f'LISTEN {migration.CHANNEL}')

    @classmethod
    def tearDownClass(cls):
        cls.listen.close()
        guard.LegacyActualLinksPostgresTests.tearDownClass.__func__(cls)

    def setUp(self):
        for schema in ('Learner', 'curriculum', 'enrolment', 'MBA'):
            self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.db.execute('''CREATE TABLE public.platform_read_models(id bigserial PRIMARY KEY,
            model_key text,scope_type text,scope_id text,schema_version integer DEFAULT 2,
            payload jsonb DEFAULT '{}',source_revision jsonb DEFAULT '{}',expires_at timestamptz,
            UNIQUE(model_key,scope_type,scope_id))''')
        extra = {
            'learner_progress_entries': 'id learner_id quiz_ref component_ref actual_seconds passed deleted_at ssot_updated_at',
            'learner_training_plan_weeks': 'id plan_module_id curriculum_week_id position',
            'learner_training_plan_components': 'id plan_week_id curriculum_component_id position',
            'learner_progress_historical_components': 'progress_id historical_component_ref',
            'learner_activity_reporting_segments': 'id learner_id progress_id',
            'historical_components': 'id deleted_at',
            'quiz_course_links': 'id quiz_id module_catalogue_id week_id',
            'quiz_component_links': 'id quiz_id component_id',
        }
        for schema, name, _, fields in migration.SPECS:
            definitions = []
            for field in fields or extra[name].split():
                kind = 'text'
                if field in {'id','learner_id','enrolment_id','aptem_id','plan_module_id','plan_week_id','progress_id',
                             'source_course_id','source_catalog_activity_id','canonical_progress_id','source_id',
                             'group_id','activity_id','course_id','quiz_id','material_id','source_material_id','actual_seconds'}:
                    kind = 'bigint'
                if schema == 'curriculum' and (field == 'id' and name in {'components','weeks','historical_components'} or field == 'group_id'):
                    kind = 'text'
                if name == 'modules' and field == 'source_id':
                    kind = 'text'
                if field in {'deleted_at','ssot_updated_at'}:
                    kind = 'timestamptz'
                if field in {'payload','source_payload','settings_json','curriculum','Learning_plan','Training_plan'}:
                    kind = 'jsonb'
                if field in {'completed','passed'}:
                    kind = 'boolean'
                definitions.append(sql.SQL('{} {}').format(sql.Identifier(field), sql.SQL(kind)))
            self.db.execute(sql.SQL('CREATE TABLE {}.{} ({})').format(sql.Identifier(schema), sql.Identifier(name), sql.SQL(',').join(definitions)))
        self.db.execute('''INSERT INTO "Learner".learners(id,enrolment_id) VALUES(1,11),(2,22),(3,33);
            INSERT INTO "Learner".learner_progress_entries(id,learner_id,actual_seconds,passed) VALUES(101,1,3600,false),(201,2,1800,false);
            INSERT INTO public.platform_read_models(model_key,scope_type,scope_id,payload,expires_at)
            VALUES('coach.activity-plan','learner-profile','1','{"activityPlan":{"completed":0,"total":1}}',now()+interval '1 day'),
                  ('coach.activity-plan','learner-profile','2','{"activityPlan":{"completed":0,"total":1}}',now()+interval '1 day'),
                  ('unrelated','learner-profile','1','{}',now()+interval '1 day');
            INSERT INTO curriculum.modules(module_catalogue_id,title) VALUES('M1','First'),('M2','Second');
            INSERT INTO "Learner".learner_training_plan_modules(id,learner_id,curriculum_module_id) VALUES(10,1,'M1'),(20,2,'M2');
            INSERT INTO "Learner".learner_source_course_memberships(id,learner_id,source_course_id) VALUES(100,1,501),(200,2,502)''')
        migration.install(None, self.editor)
        self.db.commit()

    def tearDown(self):
        self.db.rollback()
        for schema in ('Learner', 'curriculum', 'enrolment', 'MBA'):
            self.db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        self.db.execute('DROP TABLE public.platform_read_models')
        self.db.commit()
        list(self.listen.notifies(timeout=.05))

    def dirty(self):
        return self.db.execute('''SELECT scope_id FROM public.platform_read_models
            WHERE expires_at<=clock_timestamp() ORDER BY scope_id''').fetchall()

    def events(self):
        return [json.loads(n.payload) for n in self.listen.notifies(timeout=.05)]

    def test_bulk_sql_updates_only_changed_owner_and_preserves_hours(self):
        self.db.execute('UPDATE "Learner".learner_progress_entries SET passed=true WHERE learner_id=1')
        self.assertEqual(self.dirty(), [('1',)])
        self.assertEqual(self.events(), [])  # NOTIFY is delivered only on commit.
        self.db.commit()
        self.assertEqual(self.events(), [{'kind': 'source', 'ids': [1]}])
        self.assertEqual(self.db.execute('SELECT actual_seconds FROM "Learner".learner_progress_entries ORDER BY id').fetchall(), [(3600,), (1800,)])

    def test_rollback_does_not_invalidate_or_notify(self):
        self.db.execute('UPDATE "Learner".learner_progress_entries SET passed=true WHERE learner_id=1')
        self.db.rollback()
        self.assertEqual(self.dirty(), [])
        self.assertEqual(self.events(), [])

    def test_noop_and_administrative_timestamp_touches_do_nothing(self):
        self.db.execute('UPDATE "Learner".learner_progress_entries SET passed=passed,ssot_updated_at=now()')
        self.db.commit()
        self.assertEqual(self.dirty(), [])
        self.assertEqual(self.events(), [])

    def test_reassignment_invalidates_both_owners_once(self):
        self.db.execute('UPDATE "Learner".learner_progress_entries SET learner_id=2 WHERE id=101')
        self.db.commit()
        self.assertEqual(self.dirty(), [('1',), ('2',)])
        self.assertEqual(self.events(), [{'kind': 'source', 'ids': [1, 2]}])

    def test_new_catalogue_activity_reaches_course_members_without_progress(self):
        self.db.execute('INSERT INTO curriculum.source_activities(id,source_course_id) VALUES(900,501)')
        self.db.commit()
        self.assertEqual(self.dirty(), [('1',)])
        self.assertEqual(self.events(), [{'kind': 'source', 'ids': [1]}])

    def test_curriculum_edit_reaches_only_assigned_module_and_copied_content(self):
        self.db.execute("UPDATE curriculum.modules SET source_id='M1' WHERE module_catalogue_id='M2'")
        self.db.commit()
        self.events()
        self.db.execute('''INSERT INTO curriculum.components(id,module_catalogue_id,title) VALUES('C1','M1','New activity')''')
        self.db.commit()
        self.assertEqual(self.events(), [{'kind': 'source', 'ids': [1, 2]}])

    def test_delete_and_soft_delete_invalidate(self):
        self.db.execute('UPDATE "Learner".learner_progress_entries SET deleted_at=now() WHERE id=101')
        self.db.execute('DELETE FROM "Learner".learner_progress_entries WHERE id=201')
        self.db.commit()
        self.assertEqual(self.dirty(), [('1',), ('2',)])
        self.assertEqual(self.events(), [{'kind': 'source', 'ids': [1]}, {'kind': 'source', 'ids': [2]}])

    def test_new_inherited_module_uses_recorded_group_dependencies(self):
        self.db.execute('''UPDATE public.platform_read_models SET payload=payload||'{"activityInheritedGroupId":"G1"}'
            WHERE model_key='coach.activity-plan' AND scope_id='1' ''')
        self.db.commit()
        self.events()
        self.db.execute("INSERT INTO curriculum.modules(module_catalogue_id,group_id) VALUES('M-new','G1')")
        self.db.commit()
        self.assertEqual(self.events(), [{'kind': 'source', 'ids': [1]}])

    def test_last_computed_module_dependencies_cover_legacy_json_assignments(self):
        self.db.execute('''UPDATE public.platform_read_models SET payload=payload||'{"activityModuleIds":["M-old"]}'
            WHERE model_key='coach.activity-plan' AND scope_id='1' ''')
        self.db.commit()
        self.events()
        self.db.execute("INSERT INTO curriculum.components(id,module_catalogue_id) VALUES('C-old','M-old')")
        self.db.commit()
        self.assertEqual(self.events(), [{'kind': 'source', 'ids': [1]}])

    def test_snapshot_completion_notifies_without_reinvalidating(self):
        self.db.execute('''UPDATE public.platform_read_models SET payload='{"activityPlan":{"completed":1,"total":1}}'
            WHERE model_key='coach.activity-plan' AND scope_id='1' ''')
        self.db.commit()
        self.assertEqual(self.dirty(), [])
        self.assertEqual(self.events(), [{'kind': 'snapshot', 'ids': [1]}])

    def test_source_write_during_build_is_delivered_after_the_busy_lease_releases(self):
        self.db.execute('''UPDATE public.platform_read_models SET source_revision='{"token":"active-build"}'
            WHERE model_key='coach.activity-plan' AND scope_id='1' ''')
        self.db.execute('UPDATE "Learner".learner_progress_entries SET passed=true WHERE id=101')
        self.db.commit()
        self.assertEqual(self.events(), [{'kind': 'source', 'ids': [1]}])
        # The builder discards its old result; another viewer cannot be left
        # waiting forever just because its request encountered this lease.
        self.db.execute('''UPDATE public.platform_read_models SET source_revision='{}'
            WHERE model_key='coach.activity-plan' AND scope_id='1' ''')
        self.db.commit()
        self.assertEqual(self.events(), [{'kind': 'source', 'ids': [1]}])
        self.assertEqual(self.dirty(), [('1',)])

    def test_every_trigger_handles_an_empty_statement_without_broad_discovery(self):
        for schema, name, _, _ in migration.SPECS:
            self.db.execute(sql.SQL('DELETE FROM {}.{} WHERE false').format(sql.Identifier(schema), sql.Identifier(name)))
        self.db.commit()
        self.assertEqual(self.events(), [])
        self.assertEqual(self.dirty(), [])

    def test_install_and_reverse_preserve_data(self):
        migration.install(None, self.editor)
        migration.uninstall(None, self.editor)
        self.db.commit()
        self.db.execute('UPDATE "Learner".learner_progress_entries SET passed=true WHERE id=101')
        self.db.commit()
        self.assertEqual(self.events(), [])
        self.assertEqual(self.dirty(), [])
