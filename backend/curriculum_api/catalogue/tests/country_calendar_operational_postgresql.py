"""Real SQL/transactions and HTTP handlers; synthetic rows and mocked provider."""
import copy
import json
import os
import threading
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from django.db import connection, connections, transaction
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from curriculum_api import country_calendars
from curriculum_api.catalogue.api import calendar_endpoints
from curriculum_api.catalogue.domain.international_holidays import canonical_holiday_id, normalize_response
from curriculum_api.catalogue.infrastructure import country_calendar_sync as sync, country_calendar_reads as reads
from curriculum_api.catalogue.tests.country_calendar_sync_fixture import create_schema, query
from curriculum_api.catalogue.tests.test_international_holidays_standalone import body


class OperationalSynchronization(unittest.TestCase):
    def setUp(self):
        create_schema()
        self.addCleanup(lambda: query('DROP SCHEMA curriculum CASCADE'))
        self.invalidate = Mock()
        self.reference = {'SA': {'country_code': 'SA', 'name': 'Synthetic Saudi Arabia', 'is_supported': True}}
        self.provider_body = body()
        self.provider = Mock(side_effect=lambda *args: normalize_response(self.provider_body, 'SA', 2030))
        self.views = SimpleNamespace(connection=connection, table_exists=lambda name: True,
                                     invalidate_curriculum_cache=self.invalidate)
        for stub in (patch.object(country_calendars, '_views', return_value=self.views),
                     patch.object(country_calendars, 'calendar_countries', return_value=self.reference),
                     patch.object(country_calendars, 'fetch_holidays', self.provider)):
            stub.start(); self.addCleanup(stub.stop)

    def run_sync(self):
        return country_calendars.ensure_calendar('SA', 2030, force=True)

    def stored(self):
        return query('SELECT * FROM curriculum.country_holiday_calendars ORDER BY id')

    def identities(self):
        return query('SELECT * FROM curriculum.calendar_holidays ORDER BY id')

    def snapshot(self, row=None):
        value = (row or self.stored()[0])['holidays']
        return json.loads(value) if isinstance(value, str) else value

    def add_holiday(self):
        self.provider_body['response']['holidays'].append({**copy.deepcopy(self.provider_body['response']['holidays'][0]),
                                                         'name': 'Second synthetic day', 'urlid': 'second'})

    def link(self, identity):
        query("INSERT INTO curriculum.cohorts VALUES ('C')")
        query("INSERT INTO curriculum.modules VALUES ('M')")
        query("INSERT INTO curriculum.cohort_calendar_holidays(cohort_id,calendar_holiday_id,decision) VALUES ('C',%s,'exclude')", [identity])
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M',%s,'include')", [identity])

    def links(self):
        return (query('SELECT * FROM curriculum.cohort_calendar_holidays'), query('SELECT * FROM curriculum.module_calendar_holidays'))

    def test_initial_import_uses_verified_columns_and_status(self):
        before = datetime.now(timezone.utc)
        row = self.run_sync()
        self.assertEqual((row['id'], row['country'], row['provider'], row['sync_status']), ('SA:2030', 'SA', 'calendarific', 'synced'))
        self.assertLessEqual(before, row['last_attempt_at']); self.assertLessEqual(row['last_attempt_at'], row['fetched_at'])
        self.assertEqual(row['last_error'], '')
        holiday = self.identities()[0]
        self.assertEqual(holiday['source_record_id'], self.snapshot(row)[0]['id'])
        self.assertEqual(holiday['id'], canonical_holiday_id('country_official', holiday['source_record_id']))
        self.assertNotEqual(holiday['id'], holiday['source_record_id'])
        self.assertEqual((holiday['country_code'], holiday['country_calendar_id']), ('SA', 'SA:2030'))
        self.assertEqual(holiday['created_at'], row['fetched_at'])
        self.invalidate.assert_called_once()

    def test_idempotent_refresh_preserves_existing_opaque_id_and_relationships(self):
        self.run_sync()
        query("UPDATE curriculum.calendar_holidays SET id='historical-opaque-ID',notes='Keep notes',color='blue'")
        self.link('historical-opaque-ID'); before_links = self.links(); created = self.identities()[0]['created_at']
        self.run_sync(); self.run_sync()
        self.assertEqual(len(self.identities()), 1)
        row = self.identities()[0]
        self.assertEqual((row['id'], row['notes'], row['color'], row['created_at']), ('historical-opaque-ID', 'Keep notes', 'blue', created))
        self.assertEqual(self.links(), before_links)

    def test_changed_date_keeps_source_and_canonical_id(self):
        self.run_sync(); original = self.identities()[0]
        self.provider_body['response']['holidays'][0]['date']['iso'] = '2030-03-02'
        self.run_sync(); changed = self.identities()[0]
        self.assertEqual((changed['id'], changed['source_record_id']), (original['id'], original['source_record_id']))
        self.assertEqual(changed['start_date'].isoformat(), '2030-03-02')
        self.assertEqual(self.snapshot()[0]['startDate'], '2030-03-02')

    def test_new_holiday_insert_and_archived_exact_identity_reactivation(self):
        self.run_sync(); original = self.identities()[0]['id']; self.link(original); links = self.links()
        query('UPDATE curriculum.calendar_holidays SET is_archived=true')
        self.add_holiday(); self.run_sync()
        rows = self.identities()
        self.assertEqual(len(rows), 2); self.assertIn(original, [r['id'] for r in rows])
        self.assertFalse(any(r['is_archived'] for r in rows)); self.assertEqual(self.links(), links)

    def test_generated_id_collision_fails_without_transferring_relationships(self):
        source = normalize_response(self.provider_body, 'SA', 2030)[0]['id']
        identity = canonical_holiday_id('country_official', source)
        query("INSERT INTO curriculum.calendar_holidays(id,source_kind,source_record_id,label,start_date,end_date) VALUES (%s,'local','unrelated','Synthetic','2030-01-01','2030-01-01')", [identity])
        self.link(identity); rows = self.identities(); links = self.links()
        with self.assertRaisesRegex(reads.CalendarUnavailable, 'conflicts with another source'): self.run_sync()
        self.assertEqual(self.identities(), rows); self.assertEqual(self.links(), links)
        self.assertEqual(self.stored()[0]['sync_status'], 'failed'); self.assertIsNone(self.stored()[0]['fetched_at'])

    def test_source_owner_conflict_fails_and_keeps_other_country(self):
        source = normalize_response(self.provider_body, 'SA', 2030)[0]['id']
        query("INSERT INTO curriculum.country_holiday_calendars(id,country,year) VALUES ('US:2030','US',2030)")
        query("INSERT INTO curriculum.calendar_holidays(id,source_kind,source_record_id,country_code,country_calendar_id,label,start_date,end_date) VALUES ('historical','country_official',%s,'US','US:2030','Synthetic','2030-01-01','2030-01-01')", [source])
        before = self.identities()
        with self.assertRaisesRegex(reads.CalendarUnavailable, 'ownership conflicts'): self.run_sync()
        self.assertEqual(self.identities(), before)

    def test_omission_preserves_last_good_snapshot_canonical_and_links(self):
        self.add_holiday(); self.run_sync(); self.link(self.identities()[0]['id'])
        before = self.stored()[0]; rows = self.identities(); links = self.links()
        self.provider_body['response']['holidays'].pop()
        with self.assertRaisesRegex(reads.CalendarUnavailable, 'omits existing identities'): self.run_sync()
        stored = self.stored()[0]
        self.assertEqual((stored['holidays'], stored['fetched_at']), (before['holidays'], before['fetched_at']))
        self.assertEqual(stored['sync_status'], 'failed'); self.assertGreater(stored['last_attempt_at'], before['last_attempt_at'])
        self.assertEqual(self.identities(), rows); self.assertEqual(self.links(), links)

    def test_missing_active_canonical_also_blocks_when_absent_from_old_snapshot(self):
        self.run_sync()
        query("INSERT INTO curriculum.calendar_holidays(id,source_kind,source_record_id,country_code,country_calendar_id,label,start_date,end_date) VALUES ('historic','country_official','extra-old','SA','SA:2030','Synthetic','2030-01-01','2030-01-01')")
        with self.assertRaisesRegex(reads.CalendarUnavailable, 'omits existing identities'): self.run_sync()
        self.assertEqual(len(self.identities()), 2)

    def test_empty_malformed_and_failed_response_keep_last_good(self):
        self.run_sync(); saved = self.stored()[0]; rows = self.identities()
        for response in ({}, {'meta': {'code': 200}, 'response': {'holidays': []}}, {'meta': {'code': 503}}):
            self.provider_body = response
            with self.subTest(response=response), self.assertRaises(reads.CalendarUnavailable): self.run_sync()
            self.assertEqual(self.stored()[0]['fetched_at'], saved['fetched_at']); self.assertEqual(self.identities(), rows)
            self.assertEqual(self.stored()[0]['holidays'], saved['holidays'])

    def test_partial_canonical_write_rolls_back_and_records_only_safe_failure(self):
        self.run_sync(); saved = self.stored()[0]; rows = self.identities(); self.add_holiday()
        actual = sync.apply_country_holidays
        def fail(*args, **kwargs):
            actual(*args, **kwargs)
            with connection.cursor() as cursor: cursor.execute('SELECT 1/0')
        with patch.object(sync, 'apply_country_holidays', side_effect=fail), self.assertRaises(reads.CalendarUnavailable) as error:
            self.run_sync()
        self.assertEqual(str(error.exception), 'Country calendar synchronization failed; saved data was retained.')
        self.assertEqual(self.identities(), rows)
        self.assertEqual(self.stored()[0]['fetched_at'], saved['fetched_at']); self.assertEqual(self.stored()[0]['holidays'], saved['holidays'])

    def test_pending_is_local_and_cache_waits_for_outer_commit(self):
        seen = []
        def provider(*args):
            seen.append(self.stored()[0]['sync_status'])
            return normalize_response(self.provider_body, 'SA', 2030)
        self.provider.side_effect = provider
        with transaction.atomic():
            self.run_sync(); self.invalidate.assert_not_called()
        self.assertEqual(seen, ['pending']); self.invalidate.assert_called_once()

    def test_outer_rollback_removes_owner_identities_and_callback(self):
        with self.assertRaisesRegex(ValueError, 'rollback'), transaction.atomic():
            self.run_sync(); raise ValueError('rollback')
        self.assertEqual(self.stored(), []); self.assertEqual(self.identities(), []); self.invalidate.assert_not_called()

    def test_initial_failure_retries_and_clears_error_without_reusing_failed_timestamp(self):
        self.provider.side_effect = reads.CalendarUnavailable('Synthetic unavailable')
        with self.assertRaises(reads.CalendarUnavailable): self.run_sync()
        failed = self.stored()[0]
        self.assertEqual(self.snapshot(failed), []); self.assertIsNone(failed['fetched_at'])
        self.provider.side_effect = lambda *a: normalize_response(self.provider_body, 'SA', 2030)
        row = self.run_sync()
        self.assertEqual(row['sync_status'], 'synced'); self.assertEqual(row['last_error'], '')
        self.assertGreater(row['last_attempt_at'], failed['last_attempt_at'])

    def test_recorded_failure_is_not_recorded_again_by_existing_api_wrapper(self):
        self.run_sync(); before = self.stored()[0]; self.invalidate.reset_mock()
        self.provider.side_effect = reads.CalendarUnavailable('Synthetic failure')
        with self.assertRaises(reads.CalendarUnavailable) as error: self.run_sync()
        failed = self.stored()[0]
        result = country_calendars.record_sync_failure(before, error.exception)
        self.assertEqual(result['status'], 'error'); self.assertEqual(self.stored()[0], failed)
        self.invalidate.assert_called_once()

    def test_failure_diagnostic_redacts_credentials(self):
        self.provider.side_effect = reads.CalendarUnavailable('Bad https://example.invalid?api_key=synthetic-secret token=secret-value')
        with self.assertRaises(reads.CalendarUnavailable) as error: self.run_sync()
        self.assertNotIn('synthetic-secret', str(error.exception)); self.assertNotIn('secret-value', self.stored()[0]['last_error'])

    def test_expiry_and_refresh_thresholds_remain_25_and_30_days(self):
        self.run_sync()
        for age, due, expired in ((24, False, False), (25, True, False), (29, True, False), (30, True, True)):
            query('UPDATE curriculum.country_holiday_calendars SET fetched_at=%s', [datetime.now(timezone.utc)-timedelta(days=age)])
            self.assertEqual((reads.cache_status(self.stored()[0])['due'], reads.cache_status(self.stored()[0])['expired']), (due, expired))
        self.provider.side_effect = reads.CalendarUnavailable('Unavailable')
        with self.assertRaises(reads.CalendarUnavailable): self.run_sync()
        with self.assertRaises(reads.CalendarUnavailable): reads.holidays_for_period('SA', '2030-01-01', read_calendars=self.stored)

    def test_concurrent_success_and_stale_failure_preserve_new_generation(self):
        self.run_sync(); observed = self.stored()[0]; started = threading.Event(); done = threading.Event(); errors = []
        def fail():
            conn = connections['default']
            try:
                started.set()
                sync.record_failure(observed, reads.CalendarUnavailable('Old failure'), connection=conn, invalidate=Mock())
            except Exception as error: errors.append(error)
            finally: conn.close(); done.set()
        with sync.locked_calendar('SA:2030', connection=connection):
            worker = threading.Thread(target=fail); worker.start()
            self.assertTrue(started.wait(2)); self.assertFalse(done.wait(.1))
            self.add_holiday(); self.run_sync()
        worker.join(4); self.assertFalse(worker.is_alive()); self.assertEqual(errors, [])
        self.assertEqual(self.stored()[0]['sync_status'], 'synced'); self.assertEqual(self.stored()[0]['last_error'], '')
        self.assertEqual(len(self.identities()), 2)

    def test_overlapping_attempts_fetch_fresh_state_after_lock(self):
        started = threading.Event(); done = threading.Event(); errors = []; fetched = []
        def second():
            conn = connections['default']
            try:
                started.set()
                sync.synchronize('SA', 2030, force=False, connection=conn,
                                 fetch_holidays=lambda *a: fetched.append(True), invalidate=Mock())
            except Exception as error: errors.append(error)
            finally: conn.close(); done.set()
        with sync.locked_calendar('SA:2030', connection=connection):
            worker = threading.Thread(target=second); worker.start()
            self.assertTrue(started.wait(2)); self.assertFalse(done.wait(.1)); self.run_sync()
        worker.join(4); self.assertFalse(worker.is_alive()); self.assertEqual(errors, []); self.assertEqual(fetched, [])
        self.assertEqual(len(self.identities()), 1)

    def test_real_import_refresh_http_and_error_contracts(self):
        factory = RequestFactory()
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
             patch.object(calendar_endpoints, 'read_calendar_countries', return_value=self.reference), \
             patch.object(country_calendars, 'saved_calendars', side_effect=self.stored), \
             patch.object(reads, 'saved_calendars', side_effect=self.stored):
            response = calendar_endpoints.country_calendars(factory.post('/', json.dumps({'country':'SA','startDate':'2030-01-01','endDate':'2030-12-31'}), content_type='application/json'))
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(json.loads(response.content)['holidays'], self.snapshot())
            refresh = lambda: calendar_endpoints.sync_country_calendars(factory.post('/', json.dumps({'country':'SA','year':2030}), content_type='application/json'))
            self.add_holiday(); response = refresh()
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(json.loads(response.content)['calendar']['status'], 'ok'); self.assertEqual(len(self.identities()), 2)
            self.provider_body['response']['holidays'].pop(); response = refresh()
            self.assertEqual(response.status_code, 207, response.content)
            self.assertEqual(json.loads(response.content)['calendar']['status'], 'error'); self.assertEqual(len(self.identities()), 2)
            self.assertEqual(calendar_endpoints.sync_country_calendars(factory.get('/')).status_code, 405)

    def test_http_roles_still_refuse_learner_without_provider(self):
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='learner')):
            response = calendar_endpoints.country_calendars(RequestFactory().post('/', '{}', content_type='application/json'))
        self.assertEqual(response.status_code, 403); self.provider.assert_not_called(); self.assertEqual(self.stored(), [])

    def test_actual_transport_annual_contract_drives_initial_import(self):
        from curriculum_api.catalogue.infrastructure.calendarific_provider import fetch_holidays
        with patch.object(country_calendars, 'fetch_holidays', fetch_holidays), \
             patch.dict(os.environ, {'CALENDARIFIC_API_KEY':'synthetic-key'}), \
             patch.object(country_calendars.requests, 'get', return_value=Mock(status_code=200, json=lambda:self.provider_body)) as transport:
            self.run_sync()
        self.assertEqual(transport.call_args.kwargs['params'], {'api_key':'synthetic-key','country':'SA','year':2030,'type':'national'})
        self.assertEqual(self.stored()[0]['sync_status'], 'synced')

    def test_actual_writer_and_batched_reader_never_mix_committed_generations(self):
        from curriculum_api.catalogue.infrastructure.holiday_store import calendar_identity_snapshot_rows
        self.run_sync(); self.add_holiday(); observed = []; errors = []
        def reader():
            conn = connections['default']
            try: observed.append(calendar_identity_snapshot_rows([('SA',2030)], connection=conn))
            except Exception as error: errors.append(error)
            finally: conn.close()
        with transaction.atomic():
            self.run_sync()
            worker = threading.Thread(target=reader); worker.start(); worker.join(4)
            self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        before_ids, before_snapshots = observed[0]
        self.assertEqual((len(before_ids), len(before_snapshots[0]['holidays'])), (1,1))
        with CaptureQueriesContext(connection) as captured:
            after_ids, after_snapshots = calendar_identity_snapshot_rows([('SA',2030)], connection=connection)
        self.assertEqual(len(captured), 1)
        self.assertEqual((len(after_ids), len(after_snapshots[0]['holidays'])), (2,2))
        self.assertEqual({r['id'] for r in after_ids}, {r['id'] for r in after_snapshots[0]['holidays']})
        self.assertEqual(after_snapshots[0]['sync_status'], 'synced')

    def test_malformed_stored_identity_fails_explicitly_without_replacing_it(self):
        self.run_sync()
        query("UPDATE curriculum.country_holiday_calendars SET holidays='[null]'::jsonb")
        before = self.stored()[0]; identities = self.identities()
        with self.assertRaisesRegex(reads.CalendarUnavailable, 'identities are malformed'): self.run_sync()
        self.assertEqual(self.stored()[0]['holidays'], before['holidays'])
        self.assertEqual(self.stored()[0]['fetched_at'], before['fetched_at']); self.assertEqual(self.identities(), identities)

    def test_calendar_provider_conflict_has_no_effect(self):
        self.run_sync()
        query("UPDATE curriculum.country_holiday_calendars SET provider='other'")
        before = self.stored(); identities = self.identities(); self.invalidate.reset_mock(); self.provider.reset_mock()
        with self.assertRaisesRegex(reads.CalendarUnavailable, 'ownership or provider conflicts'): self.run_sync()
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
             patch.object(calendar_endpoints, 'read_calendar_countries', return_value=self.reference), \
             patch.object(country_calendars, 'saved_calendars', side_effect=self.stored):
            response = calendar_endpoints.sync_country_calendars(RequestFactory().post('/', json.dumps({'country':'SA','year':2030}), content_type='application/json'))
        self.assertEqual(response.status_code, 503, response.content)
        self.assertIn('ownership or provider conflicts', json.loads(response.content)['error'])
        self.assertEqual(self.stored(), before); self.assertEqual(self.identities(), identities)
        self.invalidate.assert_not_called(); self.provider.assert_not_called()
