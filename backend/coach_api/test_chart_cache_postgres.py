"""Synthetic write events and read-through caching in disposable PostgreSQL."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
import importlib
import threading

from django.db import connections
from learner_api.test_monthly_log_status_postgres import PostgreSQLContractCase
from .services.dashboard import chart_cache

migration=importlib.import_module('learner_api.migrations.0041_coach_chart_input_cache')


class ChartInputCacheTests(PostgreSQLContractCase):
    def setUp(self):
        # The parent runner proves localhost + disposable cluster before any DDL.
        for schema in ('Coach','Learner','Audit','curriculum','enrolment'):
            self.db.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            self.db.execute(f'CREATE SCHEMA "{schema}"')
        # Source payloads use synthetic fields; these are only the identity
        # columns referenced by the production transition-table resolvers.
        columns='''id bigint,learner_id bigint,enrolment_id bigint,aptem_id text,
            learner_profile_id bigint,programme_id text,source_learner_id text,
            progress_id bigint,source_course_id bigint,source_catalog_activity_id bigint,
            canonical_progress_id bigint,occurrence_id bigint,live_session_id bigint,
            module_catalogue_id text,curriculum_module_id text,component_ref text,
            curriculum_component_ref text,historical_component_ref text,name text,
            course_id bigint,free_module_id bigint,content_ref text,programme_key text,
            source_key text,value text,scheduled_end timestamptz'''
        for schema,table,*_ in migration.SPECS:
            self.db.execute(f'CREATE TABLE "{schema}"."{table}" ({columns})')
        with self.db.transaction():
            migration.install(None,SimpleNamespace(connection=SimpleNamespace(vendor='postgresql',cursor=self.db.cursor)))
        self.db.execute('''INSERT INTO "Learner".learners(id,enrolment_id,aptem_id,programme_id)
            VALUES (1,101,'1001','p1'),(2,102,'1002','p2')''')
        self.profiles=[SimpleNamespace(id=i,enrolment_id=100+i,aptem_id=str(1000+i),email=f'{i}@example.invalid',
            programme_id=f'p{i}',learner_type='apprenticeship',full_name='Synthetic',
            _caseload_source=SimpleNamespace(id=100+i,aptem_id=str(1000+i))) for i in (1,2)]
        self.now=datetime.fromisoformat('2026-12-07T10:00:00+00:00')

    def cache(self, kind='otjh',now=None):
        return chart_cache.InputCache(self.profiles,kind,now=now or self.now)

    def seed(self):
        cache=self.cache();self.assertTrue(cache.enabled)
        cache.put({1:{'actual':7},2:{'actual':9}})

    def test_reuses_inputs_without_sources_or_background_work(self):
        self.seed()
        with patch.object(threading.Thread,'start',side_effect=AssertionError('Background work forbidden')), \
             patch('learner_api.canonical_learning.otjh_summary_bulk',side_effect=AssertionError('Source reread forbidden')), \
             patch.object(chart_cache.timezone,'now',return_value=self.now):
            result=chart_cache.otjh_totals(self.profiles)
        self.assertEqual(result,{101:{'actual':7},102:{'actual':9}})

    def test_update_invalidates_only_owner_and_rollback_leaves_cache_current(self):
        self.db.execute('INSERT INTO "Learner".learner_progress_entries(id,learner_id,value) VALUES (10,1,\'old\')')
        self.seed()
        with self.db.transaction(force_rollback=True):
            self.db.execute('UPDATE "Learner".learner_progress_entries SET value=\'new\' WHERE id=10')
        self.assertIsNotNone(self.cache().get(1))
        self.db.execute('UPDATE "Learner".learner_progress_entries SET value=\'new\' WHERE id=10')
        self.assertIsNone(self.cache().get(1));self.assertIsNotNone(self.cache().get(2))

    def test_dashboard_reuses_directory_facts_and_sees_write_without_waiting(self):
        from .services.dashboard.otjh import refresh_otjh_rows

        self.db.execute('''INSERT INTO "Learner".learner_progress_entries(learner_id,value)
            VALUES (1,'7'),(2,'9')''')
        def read(ids):
            return {100+ident: {'profile_id': ident, 'actual': float(value), 'planned': 100}
                    for ident,value in self.db.execute('''SELECT learner_id,value
                        FROM "Learner".learner_progress_entries WHERE learner_id=ANY(%s)''',
                        [[ident-100 for ident in ids]]).fetchall()}
        payload={'learners': [{'id': '1'}, {'id': '2'}]}
        with patch.object(threading.Thread,'start',side_effect=AssertionError('Background work forbidden')), \
             patch.object(chart_cache.timezone,'now',return_value=self.now), \
             patch('coach_api.services.dashboard.otjh.otjh_summary_bulk',side_effect=read) as bulk:
            chart_cache.otjh_totals(self.profiles, read_totals=bulk)
            refresh_otjh_rows(payload,self.profiles,today=self.now.date(),use_cache=True)
            self.assertEqual(bulk.call_count,1)
            self.assertEqual([row['otjhCompleted'] for row in payload['learners']],[7,9])
            self.db.execute('''UPDATE "Learner".learner_progress_entries SET value='11' WHERE learner_id=1''')
            refresh_otjh_rows(payload,self.profiles,today=self.now.date(),use_cache=True)
            self.assertEqual([call.args[0] for call in bulk.call_args_list],[[101,102],[101]])
            self.assertEqual([row['otjhCompleted'] for row in payload['learners']],[11,9])

    def test_noop_write_keeps_cache_and_reassignment_invalidates_both_owners(self):
        self.db.execute('INSERT INTO "Learner".learner_progress_entries(id,learner_id,value) VALUES (10,1,\'old\')')
        self.seed()
        self.db.execute('UPDATE "Learner".learner_progress_entries SET value=value WHERE id=10')
        self.assertIsNotNone(self.cache().get(1))
        self.db.execute('UPDATE "Learner".learner_progress_entries SET learner_id=2 WHERE id=10')
        self.assertIsNone(self.cache().get(1));self.assertIsNone(self.cache().get(2))

    def test_stale_computation_cannot_publish_after_real_write(self):
        old=self.cache()
        self.db.execute('INSERT INTO "Learner".learner_monthly_targets(learner_id) VALUES (1)')
        old.put({1:{'actual':0}})
        self.assertIsNone(self.cache().get(1))

    def test_historical_identity_change_and_external_digest_miss(self):
        cache=self.cache('attendance-kbc');cache.put({1:[]},fingerprints={1:'source-a:v1'})
        self.assertEqual(self.cache('attendance-kbc').get(1,'source-a:v1'),([], 'source-a:v1'))
        self.assertIsNone(self.cache('attendance-kbc').get(1,'source-a:v2'))
        self.profiles[0].aptem_id='new-identity'
        self.assertIsNone(self.cache('attendance-kbc').get(1,'source-a:v1'))

    def test_zero_and_unknown_survive_and_clock_expiry_does_not_need_timer(self):
        self.cache().put({1:None,2:{'actual':0}},until={1:self.now+timedelta(minutes=5)})
        self.assertEqual(self.cache().get(1),(None,''))
        self.assertEqual(self.cache().get(2),({'actual':0},''))
        self.assertIsNone(self.cache(now=self.now+timedelta(minutes=5)).get(1))
        self.assertIsNone(self.cache(now=self.now+timedelta(days=1)).get(2))

    def test_late_older_builder_does_not_overwrite_newer_cache(self):
        older=self.cache();newer=self.cache(now=self.now+timedelta(seconds=1))
        newer.put({1:{'actual':12}});older.put({1:{'actual':7}})
        self.assertEqual(self.cache().get(1)[0],{'actual':12})

    def test_raw_sql_signature_source_and_template_changes_invalidate(self):
        self.seed()
        self.db.execute('INSERT INTO "Audit".monthly_audit_signoffs(learner_id) VALUES (1001)')
        self.assertIsNone(self.cache().get(1));self.assertIsNotNone(self.cache().get(2))
        self.seed()
        self.db.execute('INSERT INTO "Coach".coach_migrated_review_template(programme_key) VALUES (\'id:p1\')')
        self.assertIsNone(self.cache().get(1));self.assertIsNotNone(self.cache().get(2))

    def test_incomplete_event_contract_never_serves_cache(self):
        self.seed()
        self.db.execute('ALTER TABLE "Learner".learner_progress_entries DISABLE TRIGGER coach_chart_event_0_update')
        self.assertFalse(self.cache().enabled)

    def test_template_change_during_first_computation_cannot_publish_stale_result(self):
        cold=self.cache()
        self.db.execute('INSERT INTO "Coach".coach_migrated_review_template(programme_key) VALUES (\'id:p1\')')
        cold.put({1:{'actual':0},2:{'actual':9}})
        self.assertIsNone(self.cache().get(1));self.assertIsNotNone(self.cache().get(2))
        cold=self.cache()
        self.db.execute('INSERT INTO "Coach".coach_migrated_review_template(programme_key) VALUES (\'\')')
        cold.put({1:{'actual':0},2:{'actual':9}})
        self.assertIsNone(self.cache().get(1));self.assertIsNone(self.cache().get(2))

    def test_deletion_invalidates_and_current_modules_are_scoped(self):
        self.db.execute('INSERT INTO "Learner".learner_training_plan_modules(id,learner_id) VALUES (1,1)')
        self.cache('attendance-live').put({1:[],2:[]})
        self.db.execute('DELETE FROM "Learner".learner_training_plan_modules WHERE id=1')
        self.assertIsNone(self.cache('attendance-live').get(1))
        self.assertIsNotNone(self.cache('attendance-live').get(2))

    def test_serialization_preserves_attendance_date_and_instants(self):
        value={'rows':[{'session_date':self.now.date(),'scheduled_start':self.now,'session_start_time':self.now.time()}],'modules':['x']}
        self.cache('attendance-live').put({1:value})
        self.assertEqual(self.cache('attendance-live').get(1)[0],value)

    def test_cache_miss_computes_only_invalidated_learner(self):
        self.seed()
        self.db.execute('INSERT INTO "Learner".learner_progress_entries(learner_id) VALUES (1)')
        with patch('learner_api.canonical_learning.otjh_summary_bulk',return_value={101:{'actual':12}}) as compute, \
             patch.object(chart_cache.timezone,'now',return_value=self.now):
            self.assertEqual(chart_cache.otjh_totals(self.profiles),{101:{'actual':12},102:{'actual':9}})
        compute.assert_called_once_with([101])

    def test_otjh_source_facts_survive_midnight_when_no_session_boundary_is_pending(self):
        with patch('learner_api.canonical_learning.otjh_summary_bulk',return_value={101:{'actual':7},102:{'actual':9}}) as compute:
            with patch.object(chart_cache.timezone,'now',return_value=self.now):
                first=chart_cache.otjh_totals(self.profiles)
            with patch.object(chart_cache.timezone,'now',return_value=self.now+timedelta(days=1)):
                self.assertEqual(chart_cache.otjh_totals(self.profiles),first)
        compute.assert_called_once()

    def test_external_register_detects_insert_correction_and_delete_without_timestamp_update(self):
        from learner_api import attendance
        self.db.execute('DROP TABLE IF EXISTS public.kbc_attendance')
        self.db.execute('''CREATE TABLE public.kbc_attendance
            ("ID" text,"key" text,"date" date,"Attendance" int,attendance_status text,
             module text,lecture_name text,created_at timestamptz)''')
        self.db.execute('''INSERT INTO public.kbc_attendance VALUES
            ('1001','one','2026-12-01',1,'present','M','S','2026-12-01')''')
        with patch('coach_api.bulk_register.register_rows',return_value={'1':[],'2':[]}), \
             patch.object(attendance,'_kbc_attendance_connection_string',return_value=self.dsn), \
             patch.object(chart_cache.timezone,'now',return_value=self.now), \
             patch.object(attendance,'_normalize_kbc_attendance_row',wraps=attendance._normalize_kbc_attendance_row) as decode:
            first=chart_cache.attendance_summaries(self.profiles)
            self.assertEqual(first['1']['attendance'],100);self.assertEqual(decode.call_count,1)
            self.assertEqual(chart_cache.attendance_summaries(self.profiles),first)
            self.assertEqual(decode.call_count,1)
            self.db.execute('UPDATE public.kbc_attendance SET "Attendance"=0')
            self.assertEqual(chart_cache.attendance_summaries(self.profiles)['1']['attendance'],0)
            self.assertEqual(decode.call_count,2)
            self.db.execute('DELETE FROM public.kbc_attendance')
            self.assertEqual(chart_cache.attendance_summaries(self.profiles),{})
            self.db.execute('''INSERT INTO public.kbc_attendance VALUES
                ('1001','two','2026-12-02',1,'present','M','S','2026-12-02')''')
            self.assertEqual(chart_cache.attendance_summaries(self.profiles)['1']['attendance'],100)
            self.assertEqual(decode.call_count,3)

    def test_expiry_uses_business_midnight_across_dst(self):
        now=datetime.fromisoformat('2027-03-28T00:00:00+00:00')
        self.assertEqual(chart_cache.tomorrow(now).timestamp()-now.timestamp(),23*3600)
