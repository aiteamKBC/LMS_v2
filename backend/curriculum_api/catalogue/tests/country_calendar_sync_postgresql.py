"""Synthetic PostgreSQL: retained 3C safeguards plus the approved 3C.5 contract."""
import json
import ast
from pathlib import Path
import threading
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from django.db import connection, connections, transaction
from django.test.utils import CaptureQueriesContext

from curriculum_api import country_calendars
from curriculum_api.catalogue.infrastructure import country_calendar_sync as sync
from curriculum_api.catalogue.infrastructure.country_calendar_reads import CalendarUnavailable, holidays_for_period
from curriculum_api.catalogue.infrastructure.module_calendar import prepare_module_calendars
from curriculum_api.catalogue.tests.module_calendar_postgresql import ModuleCalendarPostgreSQL, query
from curriculum_api.catalogue.tests.country_calendar_sync_fixture import create_schema


class FailureSafety(unittest.TestCase):
    def setUp(self):
        self.assertEqual(connection.settings_dict['HOST'],'127.0.0.1')
        self.assertEqual(connection.settings_dict['NAME'],'phase1f')
        create_schema()
        self.addCleanup(lambda:query('DROP SCHEMA curriculum CASCADE'))
        self.holidays=[{'id':'synthetic-public','label':'Synthetic','startDate':'2030-02-01','endDate':'2030-02-01','source':'calendarific','country':'SA'}]
        self.stamp=datetime.now(timezone.utc)-timedelta(days=31)
        query('INSERT INTO curriculum.country_holiday_calendars(id,country,year,holidays,fetched_at,last_error) VALUES (%s,%s,%s,%s,%s,%s)',
              ['SA:2030','SA',2030,json.dumps(self.holidays),self.stamp,''])
        self.invalidate=Mock()
        self.views=SimpleNamespace(connection=connection,table_exists=lambda name:True,
            table_name=lambda name:'curriculum.'+name,json_db_value=json.dumps,
            rows_as_dicts=lambda c:[dict(zip([d[0] for d in c.description],r)) for r in c.fetchall()],
            invalidate_curriculum_cache=self.invalidate)

    def row(self, key='SA:2030'):
        with sync.locked_calendar(key,connection=connection) as row:return row

    def test_failure_keeps_last_good_and_expiry_still_blocks_scheduling(self):
        original=self.row()
        result=sync.record_failure(original,CalendarUnavailable('Synthetic outage'),connection=connection,invalidate=self.invalidate)
        stored=self.row()
        self.assertEqual(stored['holidays'],original['holidays'])
        self.assertEqual(stored['fetched_at'],original['fetched_at'])
        self.assertEqual(result['count'],1);self.assertTrue(result['expired'])
        self.assertEqual(stored['last_error'],'Synthetic outage')
        self.invalidate.assert_called_once()
        with self.assertRaises(CalendarUnavailable):holidays_for_period('SA','2030-01-01',read_calendars=lambda:[stored])

    def test_late_failure_does_not_overwrite_new_success(self):
        observed=self.row()
        query("UPDATE curriculum.country_holiday_calendars SET fetched_at=%s,last_error=''",[datetime.now(timezone.utc)])
        fresh=self.row()
        sync.record_failure(observed,CalendarUnavailable('Old failure'),connection=connection,invalidate=self.invalidate)
        self.assertEqual(self.row(),fresh);self.invalidate.assert_not_called()

    def test_failure_rollback_has_no_cache_effect(self):
        observed=self.row()
        with self.assertRaises(ValueError),transaction.atomic():
            sync.record_failure(observed,CalendarUnavailable('Synthetic'),connection=connection,invalidate=self.invalidate)
            self.invalidate.assert_not_called()
            raise ValueError('Rollback')
        self.assertEqual(self.row(),observed);self.invalidate.assert_not_called()

    def test_existing_snapshot_writer_defers_cache_until_commit(self):
        with patch.object(country_calendars,'_views',return_value=self.views), \
             patch.object(country_calendars,'calendar_countries',return_value={'SA':{'is_supported':True}}), \
             patch.object(country_calendars,'fetch_holidays',return_value=self.holidays):
            with transaction.atomic():
                country_calendars.ensure_calendar('SA',2030,force=True)
                self.invalidate.assert_not_called()
            self.invalidate.assert_called_once()

    def test_existing_snapshot_write_rollback_keeps_previous_generation(self):
        original=self.row()
        with patch.object(country_calendars,'_views',return_value=self.views), \
             patch.object(country_calendars,'calendar_countries',return_value={'SA':{'is_supported':True}}), \
             patch.object(country_calendars,'fetch_holidays',return_value=self.holidays):
            with self.assertRaises(ValueError),transaction.atomic():
                country_calendars.ensure_calendar('SA',2030,force=True)
                raise ValueError('Synthetic outer rollback')
        self.assertEqual(self.row(),original);self.invalidate.assert_not_called()

    def test_real_sync_entry_blocks_unproven_replacement_without_transport(self):
        # 3C.5 explicitly restores annual requests. Unproven replacement now
        # means an omission, not every provider response. Keep the test ID and
        # last-good assertion, exercising the real guard after a mocked fetch.
        original=self.row()
        with patch.object(country_calendars,'_views',return_value=self.views), \
             patch.object(country_calendars,'calendar_countries',return_value={'SA':{'is_supported':True}}), \
             patch.object(country_calendars,'fetch_holidays',return_value=[{**self.holidays[0],'id':'different-public'}]), \
             patch.object(country_calendars.requests,'get') as get:
            with self.assertRaisesRegex(CalendarUnavailable,'omits existing identities'):
                country_calendars.ensure_calendar('SA',2030,force=True)
            get.assert_not_called()
        stored=self.row()
        self.assertEqual(stored['holidays'],original['holidays'])
        self.assertEqual(stored['fetched_at'],original['fetched_at'])
        self.assertEqual(stored['sync_status'],'failed')
        self.invalidate.assert_called_once()

    def test_current_saved_calendar_still_returns_without_refresh(self):
        query('UPDATE curriculum.country_holiday_calendars SET fetched_at=%s',[datetime.now(timezone.utc)])
        original=self.row()
        with patch.object(country_calendars,'_views',return_value=self.views), \
             patch.object(country_calendars,'calendar_countries',return_value={'SA':{'is_supported':True}}), \
             patch.object(country_calendars.requests,'get') as get:
            self.assertEqual(country_calendars.ensure_calendar('SA',2030),original)
            get.assert_not_called()

    def test_actual_historical_failure_method_with_only_retention_correction(self):
        # Execute the actual historical test body on this normalized fixture;
        # never invoke its migration-based setUp or Django test discovery.
        from curriculum_api.catalogue.tests.parity.composition_test_support import composition_fixture
        from curriculum_api.catalogue.infrastructure import country_calendar_reads
        tree=ast.parse(Path(__file__).with_name('tests_delivery_calendars.py').read_text())
        official=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='official')
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='DeliveryCalendarPersistenceTests')
        method=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='test_failed_sync_is_visible_and_expired_provider_data_is_retained')
        self.views.parse_json_value=lambda value,default:json.loads(value) if isinstance(value,str) else value
        env=dict(composition_fixture=composition_fixture,country_calendars=country_calendars,views=self.views,
                 connection=connection,datetime=datetime,timedelta=timedelta,timezone=timezone)
        exec(compile(ast.Module(body=[official,method],type_ignores=[]),'historical_retention_test','exec'),env)
        query('DELETE FROM curriculum.country_holiday_calendars')
        with patch.object(country_calendars,'_views',return_value=self.views), \
             patch.object(country_calendars,'calendar_countries',return_value={'SA':{'is_supported':True}}), \
             patch.object(country_calendars,'saved_calendars',side_effect=lambda:[self.row('SA:2026')]), \
             patch.object(country_calendar_reads,'saved_calendars',side_effect=lambda:[self.row('SA:2026')]):
            env[method.name](self)

    def test_concurrent_failure_waits_then_observes_committed_success(self):
        observed=self.row();started=threading.Event();done=threading.Event();errors=[]
        def fail():
            conn=connections['default']
            try:
                started.set()
                sync.record_failure(observed,CalendarUnavailable('Stale failure'),connection=conn,invalidate=self.invalidate)
            except Exception as exc:errors.append(exc)
            finally:conn.close();done.set()
        with sync.locked_calendar('SA:2030',connection=connection):
            worker=threading.Thread(target=fail);worker.start()
            self.assertTrue(started.wait(2));self.assertFalse(done.wait(.15))
            query("UPDATE curriculum.country_holiday_calendars SET fetched_at=%s,last_error=''",[datetime.now(timezone.utc)])
        worker.join(4);self.assertFalse(worker.is_alive());self.assertEqual(errors,[])
        self.assertEqual(self.row()['last_error'],'');self.invalidate.assert_not_called()

    def test_concurrent_lock_rechecks_the_latest_snapshot(self):
        started=threading.Event();rows=[];errors=[]
        def read():
            conn=connections['default']
            try:
                started.set()
                with sync.locked_calendar('SA:2030',connection=conn) as row:rows.append(row)
            except Exception as exc:errors.append(exc)
            finally:conn.close()
        stamp=datetime.now(timezone.utc)
        with sync.locked_calendar('SA:2030',connection=connection):
            worker=threading.Thread(target=read);worker.start();self.assertTrue(started.wait(2))
            query('UPDATE curriculum.country_holiday_calendars SET fetched_at=%s',[stamp])
        worker.join(4);self.assertFalse(worker.is_alive());self.assertEqual(errors,[])
        self.assertEqual(rows[0]['fetched_at'],stamp)


class CoherentReads(ModuleCalendarPostgreSQL):
    def test_combined_definitions_keep_existing_public_id_tie_order(self):
        from curriculum_api.catalogue.infrastructure import holiday_store
        for canonical,public in [('Z-canonical','aaa-public'),('B-canonical','zzz-public')]:
            query("INSERT INTO curriculum.calendar_holidays(id,source_record_id,source_kind,country_code,is_archived,label,start_date,end_date) VALUES (%s,%s,'country_official','US',false,'Synthetic','2030-02-01','2030-02-01')",[canonical,public])
        try:
            prior=holiday_store.calendar_identity_rows(connection=connection)
            current,_=holiday_store.calendar_identity_snapshot_rows([('US',2030)],connection=connection)
            self.assertEqual([r['id'] for r in current],[r['id'] for r in prior])
        finally:query("DELETE FROM curriculum.calendar_holidays WHERE id IN ('Z-canonical','B-canonical')")

    def test_commit_between_definition_read_and_resolution_never_mixes_generations(self):
        self.snapshot()
        modules=[{**r,'calendar_country_code':'US'} for r in self.modules()]
        fired=[];errors=[]
        def writer():
            conn=connections['default']
            try:
                with transaction.atomic(using=conn.alias),conn.cursor() as cursor:
                    cursor.execute("UPDATE curriculum.calendar_holidays SET is_archived=true WHERE id='U'")
                    cursor.execute("UPDATE curriculum.country_holiday_calendars SET holidays='[]'::jsonb")
            except Exception as exc:errors.append(exc)
            finally:conn.close()
        def interleave(execute,sql,params,many,context):
            result=execute(sql,params,many,context)
            if 'WITH identities AS' in sql and not fired:
                fired.append(True);worker=threading.Thread(target=writer);worker.start();worker.join(4)
                self.assertFalse(worker.is_alive())
            return result
        try:
            with connection.execute_wrapper(interleave),CaptureQueriesContext(connection) as captured:
                before=prepare_module_calendars(modules)
            self.assertEqual(errors,[]);self.assertEqual(fired,[True])
            self.assertEqual(len(self.snapshot_queries(captured)),1)
            self.assertEqual([h['id'] for h in before[0]['holidayCalendar']['effectiveHolidays']],['public-U'])
            after=prepare_module_calendars(modules)
            self.assertEqual(after[0]['holidayCalendar']['effectiveHolidays'],[])
        finally:query("UPDATE curriculum.calendar_holidays SET is_archived=false WHERE id='U'")

    def test_combined_read_preserves_empty_hidden_decisions(self):
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','U','exclude')")
        self.snapshot(identity='unknown-public')
        result=prepare_module_calendars([{**self.modules()[0],'calendar_country_code':'US'}])[0]['holidayCalendar']
        self.assertEqual(result['decisions'],[{'calendarHolidayId':'U','decision':'exclude'}])
        self.assertEqual(result['effectiveHolidays'][0]['id'],'unknown-public')
        self.assertFalse(result['effectiveHolidays'][0]['editable'])
