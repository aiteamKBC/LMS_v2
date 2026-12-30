"""Actual queue ORM in a separately verified in-memory SQLite database; provider doubles."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from io import StringIO
from unittest.mock import Mock, patch

from django.conf import settings
from django.core.cache import cache
from django.db import connections
from django.test.utils import CaptureQueriesContext
from django.utils import timezone as clock

from coach_api.models import CoachingRecordingJob, CoachingCalendarIndex, CoachingCalendarMeeting
from coach_api import recordings_jobs as jobs
from coach_api import recordings_api as api
from coach_api import recordings_calendar_sync as sync
from coach_api import recordings_transport as transport
from coach_api import views
from coach_api.management.commands import process_coaching_recordings as process
from coach_api.management.commands import diagnose_coaching_recordings as diagnose
from django.core.management.base import CommandError

OWNER = 'coach@example.invalid'
CONTEXT = {'owner': OWNER, 'event': 'event', 'start': '2026-10-20T09:00:00+00:00', 'end': '2026-10-20T10:00:00+00:00'}
EVENT = {'id': 'event', 'start': {'dateTime': CONTEXT['start']}, 'end': {'dateTime': CONTEXT['end']}}


class RecordingJobsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert settings.COACH_TEST_MODE
        assert all(config['ENGINE'] == 'django.db.backends.sqlite3' for config in settings.DATABASES.values())
        cls.alias = 'coaching_job_memory'
        config = deepcopy(connections['default'].settings_dict)
        config['NAME'] = ':memory:'
        connections.databases[cls.alias] = config
        assert connections[cls.alias].vendor == 'sqlite' and connections[cls.alias].settings_dict['NAME'] == ':memory:'
        with connections[cls.alias].schema_editor() as editor:
            editor.create_model(CoachingRecordingJob)
            editor.create_model(CoachingCalendarIndex)
            editor.create_model(CoachingCalendarMeeting)

    @classmethod
    def tearDownClass(cls):
        connections[cls.alias].close()
        del connections[cls.alias]
        del connections.databases[cls.alias]

    def setUp(self):
        cache.clear()
        self.addCleanup(patch.stopall)
        patch('socket.socket', side_effect=AssertionError('Live network forbidden')).start()
        patch.object(jobs.router, 'db_for_read', return_value=self.alias).start()
        patch.object(jobs.router, 'db_for_write', return_value=self.alias).start()
        patch.object(api, '_coaches', return_value=[{'email': OWNER, 'name': 'Coach'}]).start()
        self.start_workers_function = jobs.start_workers
        self.workers = patch.object(jobs, 'start_workers', return_value=False).start()
        CoachingCalendarIndex.objects.using(self.alias).all().delete()
        CoachingRecordingJob.objects.using(self.alias).all().delete()

    def make(self, kind='evidence', context=None, **changes):
        context = context or CONTEXT
        defaults = {'key': jobs.job_key(kind, context), 'kind': kind, 'context': context, 'owner_email': OWNER,
                    'next_run_at': clock.now(), 'result': {'event': EVENT}, **changes}
        return CoachingRecordingJob.objects.using(self.alias).create(**defaults)

    def test_repeated_calendar_reads_coalesce_one_durable_job_and_publish_pending(self):
        start, end = datetime(2026, 10, 20, tzinfo=timezone.utc), datetime(2026, 10, 21, tzinfo=timezone.utc)
        for _ in range(3):
            result = jobs.calendar_snapshots([{'email': OWNER}], start, end)
            self.assertTrue(result[0]['pending'])
            self.assertIsNone(result[0]['events'])
        self.assertEqual(CoachingRecordingJob.objects.count(), 1)

    def test_existing_calendar_poll_reads_live_state_once_without_queue_writes(self):
        context = {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00',
                   'end': '2026-10-21T00:00:00+00:00'}
        row = self.make('calendar', context, state='failed', error_code='calendar_access_denied',
                        retryable=False, next_run_at=clock.now() + timedelta(hours=1))
        with CaptureQueriesContext(connections[self.alias]) as queries:
            first = jobs.ensure_jobs([('calendar', context)], include_result=False)
        self.assertEqual(len(queries), 1)
        self.assertNotIn('"result"', queries[0]['sql'])
        self.assertEqual(first[row.key].error_code, 'calendar_access_denied')
        # Job state must be re-read on the next poll rather than cached.
        CoachingRecordingJob.objects.filter(pk=row.pk).update(state='idle', error_code='')
        second = jobs.ensure_jobs([('calendar', context)], include_result=False)
        self.assertEqual(second[row.key].state, 'idle')
        self.assertEqual(second[row.key].error_code, '')
        self.assertEqual(second[row.key].next_run_at, row.next_run_at)
        self.assertEqual(self.workers.call_count, 2)

    def saved_calendar(self, events=None, **changes):
        from coach_api.recordings_index import publish_calendar_index
        context = {'owner': OWNER, 'start': '2026-10-01T00:00:00+00:00',
                   'end': '2026-11-01T00:00:00+00:00'}
        stamp = clock.now() - timedelta(minutes=5)
        events = [EVENT] if events is None else events
        row = self.make('calendar', context, result={'events': events}, state='idle',
                        last_success_at=stamp, next_run_at=stamp + timedelta(hours=1), **changes)
        publish_calendar_index(row.key, context, events, stamp)
        return row

    def test_saved_calendar_poll_uses_three_queries_and_reads_live_job_state(self):
        row = self.saved_calendar()
        start, end = datetime(2026, 10, 20, tzinfo=timezone.utc), datetime(2026, 10, 21, tzinfo=timezone.utc)
        with CaptureQueriesContext(connections[self.alias]) as queries:
            first = jobs.calendar_snapshots([{'email': OWNER}], start, end)[0]
        self.assertEqual(len(queries), 3)
        self.assertNotIn('"result"', queries[0]['sql'])
        self.assertEqual(first['events'][0]['id'], EVENT['id'])
        self.assertFalse(first['pending'])
        self.assertIsNone(first['error'])
        CoachingRecordingJob.objects.filter(pk=row.pk).update(
            state='failed', error_code='calendar_access_denied', retryable=False)
        second = jobs.calendar_snapshots([{'email': OWNER}], start, end)[0]
        self.assertEqual(second['events'], first['events'])
        self.assertEqual(second['error'], {'code': 'calendar_access_denied', 'retryable': False})
        self.assertEqual(self.workers.call_count, 2)

    def test_calendar_priority_update_keeps_due_running_future_and_owner_boundaries(self):
        now = clock.now()
        old = now - timedelta(hours=2)
        events = [EVENT, {**EVENT, 'id': 'future'}, {**EVENT, 'id': 'running'}]
        calendar = self.saved_calendar(events)
        due = self.make(next_run_at=old, state='queued')
        future = self.make(context={**CONTEXT, 'event': 'future'},
                           next_run_at=now + timedelta(hours=1), state='idle')
        running = self.make(context={**CONTEXT, 'event': 'running'}, next_run_at=old, state='running')
        unrelated = self.make(context={**CONTEXT, 'owner': 'other@example.invalid'},
                              owner_email='other@example.invalid', next_run_at=old)
        CoachingRecordingJob.objects.all().update(updated_at=old)
        CoachingRecordingJob.objects.filter(pk=calendar.pk).update(next_run_at=old)
        start, end = datetime(2026, 10, 20, tzinfo=timezone.utc), datetime(2026, 10, 21, tzinfo=timezone.utc)
        with patch.object(jobs.timezone, 'now', return_value=now), \
                CaptureQueriesContext(connections[self.alias]) as queries:
            jobs.calendar_snapshots([{'email': OWNER}], start, end)
        self.assertEqual(sum(query['sql'].startswith('UPDATE') for query in queries), 1)
        for row in (calendar, due):
            row.refresh_from_db()
            self.assertEqual(row.updated_at, now)
        for row in (future, running, unrelated):
            row.refresh_from_db()
            self.assertEqual(row.updated_at, old)
        self.assertEqual(running.state, 'running')
        self.assertEqual(due.state, 'queued')
        self.assertEqual(CoachingRecordingJob.objects.count(), 5)

    def test_calendar_refresh_still_requeues_saved_calendar_and_evidence(self):
        calendar = self.saved_calendar()
        evidence = self.make(state='failed', error_code='recordings_unavailable', retryable=False,
                             next_run_at=clock.now() + timedelta(hours=1))
        start, end = datetime(2026, 10, 20, tzinfo=timezone.utc), datetime(2026, 10, 21, tzinfo=timezone.utc)
        result = jobs.calendar_snapshots([{'email': OWNER}], start, end, refresh=True)[0]
        calendar.refresh_from_db()
        evidence.refresh_from_db()
        self.assertEqual(calendar.state, 'queued')
        self.assertEqual(evidence.state, 'queued')
        self.assertEqual(evidence.error_code, '')
        self.assertTrue(evidence.retryable)
        self.assertEqual(result['events'][0]['id'], EVENT['id'])
        self.assertTrue(result['pending'])
        self.assertIsNotNone(result['syncedAt'])

    def test_multiple_coaches_prioritize_calendars_without_focusing_evidence(self):
        from coach_api.recordings_index import publish_calendar_index
        first = self.saved_calendar()
        other = 'other@example.invalid'
        context = {**first.context, 'owner': other}
        second = self.make('calendar', context, owner_email=other, state='idle',
                           last_success_at=first.last_success_at, next_run_at=clock.now())
        publish_calendar_index(second.key, context, [EVENT], second.last_success_at)
        evidence = [self.make(), self.make(context={**CONTEXT, 'owner': other}, owner_email=other)]
        old = clock.now() - timedelta(hours=1)
        CoachingRecordingJob.objects.all().update(updated_at=old, next_run_at=old)
        start, end = datetime(2026, 10, 20, tzinfo=timezone.utc), datetime(2026, 10, 21, tzinfo=timezone.utc)
        result = jobs.calendar_snapshots([{'email': OWNER}, {'email': other}], start, end)
        self.assertEqual(len(result), 2)
        self.assertTrue(all(row['events'][0]['id'] == EVENT['id'] for row in result))
        for row in evidence:
            row.refresh_from_db()
            self.assertEqual(row.updated_at, old)
        for row in (first, second):
            row.refresh_from_db()
            self.assertGreater(row.updated_at, old)

    def test_successful_empty_discovery_is_distinct_from_pending_failed_and_no_teams(self):
        row = self.make(result={'artifacts': []}, state='idle', last_success_at=clock.now())
        media = jobs.source_summary(row)
        self.assertEqual(media['check'], {'state': 'complete', 'checkedAt': row.last_success_at.isoformat(), 'reason': 'no-recordings-returned'})
        self.assertEqual(media['readyCount'], 0)
        # The thin calendar projection retains this reason without fetching the
        # saved event body or issuing another provider request.
        row.result['noTeams'] = True
        row.save(update_fields=['result'])
        projected = jobs.evidence_jobs([CONTEXT])
        self.assertEqual(jobs.source_summary(next(iter(projected.values())))['check']['reason'], 'no-teams-link')
        row.error_code = 'evidence_unavailable'
        self.assertEqual(jobs.source_summary(row)['check']['state'], 'failed')
        self.assertNotIn('reason', jobs.source_summary(row)['check'])
        row.last_success_at = None
        row.error_code = ''
        self.assertEqual(jobs.source_summary(row)['check']['state'], 'pending')
        self.assertNotIn('reason', jobs.source_summary(row)['check'])
        self.assertEqual(jobs.source_summary(None)['check'], {'state': 'pending', 'checkedAt': None})

    def test_diagnostic_reads_do_not_enqueue_renew_retries_or_download_evidence(self):
        context = {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'}
        row = self.make('calendar', context)
        jobs.complete(row, {'events': [EVENT]}, seconds=300)
        evidence = self.make(state='idle', last_success_at=clock.now(), result={'artifacts': []})
        before = list(CoachingRecordingJob.objects.order_by('key').values())
        output = StringIO()
        with patch.object(diagnose, 'source_dsn', return_value='private-source'), \
                patch.object(diagnose, 'source_counts', return_value={'state': 'available', 'dashboard': {'completed_reports': 0}}) as read:
            diagnose.Command(stdout=output).handle(coach_email=OWNER, start='2026-10-20', end='2026-10-20', time_zone='UTC')
        import json
        result = json.loads(output.getvalue())
        self.assertEqual(result['calendar']['eventCount'], 1)
        self.assertEqual(result['recordingChecks'], {'no-recordings-returned': 1})
        self.assertEqual(result['source']['dashboard']['completed_reports'], 0)
        self.assertNotIn('private-source', output.getvalue())
        self.assertEqual(read.call_args.args[2:4], (datetime(2026,10,20,tzinfo=timezone.utc),datetime(2026,10,21,tzinfo=timezone.utc)))
        self.assertEqual(list(CoachingRecordingJob.objects.order_by('key').values()), before)
        self.workers.assert_not_called()

    def test_diagnostic_source_failure_is_not_reported_as_an_empty_success(self):
        output = StringIO()
        with patch.object(diagnose, 'source_dsn', return_value='private-source'), \
                patch.object(diagnose, 'source_counts', side_effect=RuntimeError('secret private-source')):
            diagnose.Command(stdout=output).handle(coach_email=OWNER, start='2026-10-20', end='2026-10-20', time_zone='UTC')
        import json
        result = json.loads(output.getvalue())
        self.assertEqual(result['source'], {'state': 'unavailable', 'errorType': 'RuntimeError'})
        self.assertNotIn('secret', output.getvalue())
        self.assertFalse(CoachingRecordingJob.objects.exists())
        self.workers.assert_not_called()

    def test_diagnostic_source_connection_is_read_only_scoped_and_does_not_return_report_bodies(self):
        with patch('psycopg.conninfo.conninfo_to_dict', return_value={'host': 'source.example.invalid', 'dbname': 'source'}), \
                patch('psycopg.connect') as connect:
            cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchone.side_effect = [{'sessions': 4, 'linked': 0, 'completed_reports': 0, 'transcripts': 0},
                {'sessions': 0, 'completed_reports': 0}]
            start, end = datetime(2026,10,20,tzinfo=timezone.utc), datetime(2026,10,21,tzinfo=timezone.utc)
            result = diagnose.source_counts('private-source', OWNER, start, end, start.date(), start.date())
        self.assertEqual(result['state'], 'available')
        self.assertEqual(result['dashboard']['linked'], 0)
        self.assertEqual(connect.call_args.kwargs['options'], '-c default_transaction_read_only=on')
        reads = cursor.execute.call_args_list
        self.assertTrue(all(call.args[0].lstrip().startswith(('SELECT', 'SET LOCAL')) for call in reads))
        self.assertTrue(all(call.args[1][:3] == [OWNER, start, end] for call in reads[1:]))
        self.assertNotIn('private-source', str(result))
        self.assertTrue(all(call.args[0].startswith('SELECT count(*) AS sessions') for call in reads[1:]))

    def test_diagnostic_rejects_invalid_scope_before_any_read_or_worker(self):
        for arguments in ({'start': '2026-10-20', 'end': '2026-10-19'},
                          {'start': '2026-10-01', 'end': '2026-11-01'},
                          {'start': '2026-10-20', 'end': '2026-10-20', 'time_zone': 'Unknown/Zone'}):
            with self.assertRaises(CommandError), patch.object(diagnose, 'source_dsn') as source:
                diagnose.Command(stdout=StringIO()).handle(**{'coach_email': OWNER, 'time_zone': 'UTC', **arguments})
            source.assert_not_called()
        self.assertFalse(CoachingRecordingJob.objects.exists())
        self.workers.assert_not_called()

    def failed_account(self, **changes):
        return self.make('calendar', {'owner': OWNER, 'start': '2026-10-19T00:00:00+00:00', 'end': '2026-10-20T00:00:00+00:00'},
            state='failed', error_code='calendar_not_found', retryable=False, attempts=1,
            next_run_at=clock.now() + timedelta(hours=24), **changes)

    def test_failed_account_is_reused_across_dates_without_becoming_pending_or_extending_deadline(self):
        previous = self.failed_account()
        start, end = datetime(2026, 10, 20, tzinfo=timezone.utc), datetime(2026, 10, 21, tzinfo=timezone.utc)
        for _ in range(3):
            result = jobs.calendar_snapshots([{'email': OWNER}], start, end)[0]
            self.assertEqual(result['error'], {'code': 'calendar_not_found', 'retryable': False})
            self.assertFalse(result['pending'])
            self.assertIsNone(result['events'])
        current = CoachingRecordingJob.objects.exclude(pk=previous.pk).get()
        self.assertEqual(current.next_run_at, previous.next_run_at)
        self.assertEqual(current.attempts, 0)
        self.assertIsNone(jobs.claim_job(('calendar',)))

    def test_manual_refresh_can_recover_an_account_and_new_success_overrides_old_window_failure(self):
        failed = self.failed_account()
        context = {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'}
        jobs.ensure_jobs([('calendar', context)])
        self.assertIsNone(jobs.claim_job(('calendar',)))
        jobs.ensure_jobs([('calendar', context)], refresh=True)
        # A normal browser poll must not swallow an explicit retry before the
        # worker gets its slot, even while another window still has the error.
        jobs.ensure_jobs([('calendar', context)])
        current = jobs.claim_job(('calendar',))
        self.assertEqual(current.context, context)
        with patch.object(jobs.timezone, 'now', return_value=failed.updated_at + timedelta(seconds=1)):
            jobs.complete(current, {'events': []}, seconds=300)
        failed.refresh_from_db()
        self.assertEqual(failed.state, 'queued')
        self.assertEqual(failed.error_code, '')
        later = {**context, 'end': '2026-10-22T00:00:00+00:00'}
        found = jobs.ensure_jobs([('calendar', later)])
        self.assertEqual(found[jobs.job_key('calendar', later)].state, 'queued')
        self.assertIsNotNone(jobs.claim_job(('calendar',)))

    def test_account_pause_preserves_successful_snapshots_and_does_not_affect_other_coaches_or_evidence(self):
        # A real provider failure pauses other existing windows atomically.
        failed = self.failed_account()
        context = {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'}
        old_success = clock.now() - timedelta(hours=1)
        saved = self.make('calendar', context, state='idle', result={'events': [EVENT]}, last_success_at=old_success)
        with patch.object(jobs, 'execute_job', side_effect=RuntimeError()), patch.object(jobs, 'calendar_failure',
                return_value={'code': 'calendar_not_found', 'retryable': False}):
            self.assertEqual(jobs.run_one(('calendar',)), 'failed')
        other = {**context, 'owner': 'other@example.invalid'}
        found = jobs.ensure_jobs([('calendar', context), ('calendar', other), ('evidence', CONTEXT)])
        current = found[saved.pk]
        self.assertEqual(current.result, {'events': [EVENT]})
        self.assertEqual(current.last_success_at, old_success)
        self.assertEqual(current.state, 'failed')
        self.assertEqual(found[jobs.job_key('calendar', other)].state, 'queued')
        self.assertEqual(found[jobs.job_key('evidence', CONTEXT)].state, 'queued')

    def test_expired_account_pause_allows_a_new_check(self):
        failed = self.failed_account()
        CoachingRecordingJob.objects.filter(pk=failed.pk).update(next_run_at=clock.now() - timedelta(seconds=1))
        context = {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'}
        found = jobs.ensure_jobs([('calendar', context)])
        self.assertEqual(found[jobs.job_key('calendar', context)].state, 'queued')
        self.assertIsNotNone(jobs.claim_job(('calendar',)))

    def test_temporary_calendar_failure_does_not_pause_other_date_windows(self):
        failed = self.failed_account()
        CoachingRecordingJob.objects.filter(pk=failed.pk).update(error_code='calendar_timeout', retryable=True)
        context = {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'}
        found = jobs.ensure_jobs([('calendar', context)])
        self.assertEqual(found[jobs.job_key('calendar', context)].state, 'queued')

    def test_each_account_failure_code_is_reused_but_invalid_window_requests_are_not(self):
        failed = self.failed_account()
        for index, code in enumerate(jobs.ACCOUNT_FAILURES + ('calendar_request_rejected',)):
            with self.subTest(code=code):
                CoachingRecordingJob.objects.filter(pk=failed.pk).update(error_code=code)
                context = {'owner': OWNER, 'start': f'2026-10-{21 + index}T00:00:00+00:00', 'end': f'2026-10-{22 + index}T00:00:00+00:00'}
                found = jobs.ensure_jobs([('calendar', context)])[jobs.job_key('calendar', context)]
                self.assertEqual(found.state, 'queued' if code == 'calendar_request_rejected' else 'failed')
                self.assertEqual(found.error_code, '' if code == 'calendar_request_rejected' else code)

    def test_provider_confirmed_account_failure_pauses_other_queued_windows_only(self):
        context = {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'}
        failed = self.make('calendar', context)
        queued = self.make('calendar', {**context, 'end': '2026-10-22T00:00:00+00:00'},
            result={'events': [EVENT]}, last_success_at=clock.now() - timedelta(hours=1))
        evidence = self.make()
        with patch.object(jobs, 'execute_job', side_effect=RuntimeError('Provider-private diagnostic')), patch.object(jobs, 'calendar_failure',
                return_value={'code': 'calendar_mailbox_unavailable', 'retryable': False}):
            self.assertEqual(jobs.run_one(('calendar',)), 'failed')
        failed.refresh_from_db(); queued.refresh_from_db(); evidence.refresh_from_db()
        self.assertEqual(failed.state, 'failed')
        self.assertEqual(failed.next_run_at, queued.next_run_at)
        self.assertEqual(queued.result, {'events': [EVENT]})
        self.assertEqual(evidence.state, 'queued')
        self.assertIsNone(jobs.claim_job(('calendar',)))

    def test_account_failure_does_not_replace_another_running_calendar_lease(self):
        context = {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'}
        self.make('calendar', context)
        running = []
        def fail(_row):
            running.append(self.make('calendar', {**context, 'end': '2026-10-22T00:00:00+00:00'},
                state='running', claim=jobs.uuid.uuid4(), lease_until=clock.now() + timedelta(minutes=10)))
            raise RuntimeError('Private provider response')
        with patch.object(jobs, 'execute_job', side_effect=fail), patch.object(jobs, 'calendar_failure',
                return_value={'code': 'calendar_access_denied', 'retryable': False}):
            self.assertEqual(jobs.run_one(('calendar',)), 'failed')
        claim = running[0].claim
        running[0].refresh_from_db()
        self.assertEqual(running[0].state, 'running')
        self.assertEqual(running[0].claim, claim)
        self.assertEqual(running[0].error_code, '')

    def test_stale_failed_claim_cannot_pause_other_windows(self):
        context = {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'}
        first = self.make('calendar', context)
        queued = []
        def fail(row):
            CoachingRecordingJob.objects.filter(pk=row.pk).update(claim=jobs.uuid.uuid4())
            queued.append(self.make('calendar', {**context, 'end': '2026-10-22T00:00:00+00:00'}))
            raise RuntimeError('Failure after lease was replaced')
        with patch.object(jobs, 'execute_job', side_effect=fail), patch.object(jobs, 'calendar_failure',
                return_value={'code': 'calendar_not_found', 'retryable': False}):
            self.assertEqual(jobs.run_one(('calendar',)), 'failed')
        first.refresh_from_db(); queued[0].refresh_from_db()
        self.assertEqual(first.state, 'running')
        self.assertEqual(queued[0].state, 'queued')

    def test_claim_is_exclusive_and_expired_lease_can_be_recovered_without_old_completion(self):
        self.make()
        first = jobs.claim_job(('evidence',))
        self.assertIsNone(jobs.claim_job(('evidence',)))
        CoachingRecordingJob.objects.filter(pk=first.pk).update(lease_until=clock.now()-timedelta(seconds=1), next_run_at=clock.now()-timedelta(seconds=1))
        second = jobs.claim_job(('evidence',))
        self.assertNotEqual(first.claim, second.claim)
        self.assertEqual(jobs.complete(first, {'stale': True}), 0)
        jobs.complete(second, {'current': True})
        self.assertEqual(CoachingRecordingJob.objects.get().result, {'current': True})

    def test_slow_calendar_has_one_slot_and_recordings_keep_two_slots_without_archive_claims(self):
        for index in range(4):
            self.make(context={**CONTEXT, 'event': str(index)})
        self.make('archive')
        self.make('archive', context={**CONTEXT, 'recording': 'second'})
        self.make('calendar', {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'})
        self.assertIsNotNone(jobs.claim_job(('calendar',)))
        self.assertIsNone(jobs.claim_job(('calendar',)))
        for _ in range(2):
            self.assertIsNotNone(jobs.claim_job(('evidence',)))
        self.assertIsNone(jobs.claim_job(('evidence',)))
        self.assertIsNone(jobs.claim_job(('archive',)))
        self.assertEqual(CoachingRecordingJob.objects.filter(kind='archive', state='queued').count(), 2)

    def test_new_calendar_navigation_is_not_blocked_by_older_evidence_work(self):
        self.make()
        self.make('calendar', {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'})
        self.assertEqual(jobs.claim_job(('calendar', 'evidence')).kind, 'calendar')

    def test_selected_coach_evidence_gets_priority_over_unfocused_backlog(self):
        focused = self.make()
        self.make(context={**CONTEXT, 'event': 'unfocused'})
        start, end = datetime(2026, 10, 20, tzinfo=timezone.utc), datetime(2026, 10, 21, tzinfo=timezone.utc)
        self.make('calendar', {'owner': OWNER, 'start': start.isoformat(), 'end': end.isoformat()},
            result={'events': [EVENT]}, state='idle', last_success_at=clock.now(), next_run_at=clock.now()+timedelta(hours=1))
        # Windows clocks can give every fast fixture write the same tick.
        # Model a later foreground request explicitly instead of sleeping.
        later = clock.now() + timedelta(seconds=5)
        with patch.object(jobs.timezone, 'now', return_value=later):
            jobs.calendar_snapshots([{'email': OWNER}], start, end)
            self.assertEqual(jobs.claim_job(('evidence',)).key, focused.key)

    def test_overdue_retry_cannot_starve_behind_continuously_refreshed_work(self):
        old = self.make(context={**CONTEXT, 'event': 'older'}, state='failed',
                        error_code='evidence_unavailable', next_run_at=clock.now()-timedelta(hours=2))
        self.make(context={**CONTEXT, 'event': 'recent'}, next_run_at=clock.now()-timedelta(minutes=2))
        self.assertEqual(jobs.claim_job(('evidence',), prefer_overdue=True).key, old.key)

    def test_historical_backlog_cannot_delay_a_new_occurrence(self):
        now=clock.now()
        for index in range(30):
            row=self.make(context={**CONTEXT,'event':f'historical-{index}'},state='idle',
                last_success_at=now-timedelta(days=3),next_run_at=now-timedelta(hours=4,minutes=index))
            CoachingRecordingJob.objects.filter(pk=row.pk).update(updated_at=row.last_success_at)
        recent={**CONTEXT,'event':'new-lecture','start':(now-timedelta(hours=2)).isoformat(),
                'end':(now-timedelta(hours=1)).isoformat()}
        new=self.make(context=recent)
        self.assertEqual(jobs.claim_job(('evidence',)).key,new.key)
        old=jobs.claim_job(('evidence',),prefer_overdue=True)
        self.assertTrue(old.context['event'].startswith('historical-'))

    def test_recent_maintenance_cycles_oldest_due_without_hot_row_starvation(self):
        now=clock.now()
        context={**CONTEXT,'start':(now-timedelta(hours=3)).isoformat(),
                 'end':(now-timedelta(hours=2)).isoformat()}
        old=self.make(context={**context,'event':'older-current'},state='idle',
            last_success_at=now-timedelta(minutes=40),next_run_at=now-timedelta(minutes=35))
        new=self.make(context={**context,'event':'hot-current'},state='idle',
            last_success_at=now-timedelta(minutes=10),next_run_at=now-timedelta(minutes=5))
        for row in (old,new):
            CoachingRecordingJob.objects.filter(pk=row.pk).update(updated_at=row.last_success_at)
        self.assertEqual(jobs.claim_job(('evidence',)).key,old.key)

    def test_automatic_cutover_scope_does_not_consume_old_history(self):
        old=self.make(next_run_at=clock.now()-timedelta(days=1))
        boundary=datetime(2026,11,26,tzinfo=timezone.utc)
        self.assertIsNone(jobs.claim_job(('evidence',),not_before=boundary))
        old.refresh_from_db();self.assertEqual(old.state,'queued')
        current=self.make(context={**CONTEXT,'event':'after-cutover','start':'2026-11-27T09:00:00+00:00',
            'end':'2026-11-27T10:00:00+00:00'})
        self.assertEqual(jobs.claim_job(('evidence',),not_before=boundary).key,current.key)

    def test_background_worker_reserves_every_fifth_claim_for_overdue_work(self):
        with patch.object(jobs._stop,'is_set',side_effect=[False]*6+[True]), \
                patch.object(jobs,'run_one',return_value='complete') as run:
            jobs._loop(('evidence',))
        self.assertEqual(run.call_count,6)
        self.assertEqual([call.kwargs.get('prefer_overdue',False) for call in run.call_args_list],
                         [False,False,False,False,True,False])

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_idle_backoff_resets_on_local_signal(self):
        with patch.object(jobs._stop, 'is_set', side_effect=[False]*6+[True]), \
                patch.object(jobs, 'run_one', return_value=None), \
                patch.object(jobs._wake, 'wait', side_effect=[False, False, False, False, True, False]) as wait:
            jobs._loop(('evidence',))
        self.assertEqual([call.args[0] for call in wait.call_args_list], [5, 10, 20, 30, 30, 5])

    def test_connected_idle_worker_uses_one_deadline_read_per_window(self):
        signal = Mock()
        with patch.object(jobs._listening, 'is_set', return_value=True), \
                patch.object(jobs._stop, 'is_set', side_effect=[False, False, True]), \
                patch.object(jobs, 'run_one') as claim, CaptureQueriesContext(connections[self.alias]) as queries:
            jobs._loop(('evidence',), signal)
        self.assertEqual(len(queries), 2)
        claim.assert_not_called()
        self.assertEqual([call.args[0] for call in signal.wait.call_args_list], [900, 900])

    @patch.dict('os.environ', LMS_IDLE_COALESCE='true')
    def test_four_workers_share_one_window_and_new_signal_invalidates_it(self):
        now = clock.now()
        self.make('calendar', next_run_at=now + timedelta(seconds=60))
        self.make('attendance', state='running', next_run_at=now, lease_until=now+timedelta(seconds=80))
        self.make('review-session', next_run_at=None)
        with patch.object(jobs, '_deadlines', jobs._JobDeadlines()), patch.object(
                clock, 'now', return_value=now), patch.object(jobs, '_wake'), patch.object(jobs, '_signals', []):
            with CaptureQueriesContext(connections[self.alias]) as queries:
                waits = [jobs._claim_wait(kinds) for kinds in (
                    ('calendar', 'review-link'), ('evidence',), ('evidence',), ('attendance', 'review-session'))]
            self.assertEqual(waits, [60, 900, 900, 80])
            self.assertEqual(len(queries), 1)
            self.make(next_run_at=now)
            jobs.wake_claims()
            self.assertEqual(jobs._claim_wait(('evidence',)), 0)
            CoachingRecordingJob.objects.filter(kind='evidence').update(next_run_at=None)
            with patch.object(jobs, 'monotonic', return_value=jobs._deadlines.expires + 1):
                self.assertEqual(jobs._claim_wait(('evidence',)), 900)

    def test_signal_during_deadline_select_is_not_hidden_by_shared_result(self):
        deadlines = jobs._JobDeadlines()
        def signal_on_read(execute, sql, params, many, context):
            result = execute(sql, params, many, context)
            deadlines.invalidate()
            return result
        with connections[self.alias].execute_wrapper(signal_on_read):
            self.assertGreater(deadlines.wait(('evidence',)), 890)
        self.make('evidence')
        self.assertEqual(deadlines.wait(('evidence',)), 0)

    def test_earliest_saved_deadline_interrupts_idle_wait(self):
        now = clock.now()
        self.make(next_run_at=now+timedelta(seconds=22))
        self.make('calendar', next_run_at=now)
        with patch.object(clock, 'now', return_value=now):
            self.assertEqual(jobs._claim_wait(('evidence',)), 22)
            self.assertEqual(jobs._claim_wait(('calendar',)), 0)

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_unchanged_background_requests_do_not_republish_work(self):
        with patch.object(jobs.graph_wakeup, 'enabled', return_value=True), \
                patch.object(jobs.graph_wakeup, '_publish') as publish:
            for _ in range(5):
                jobs.ensure_jobs([('evidence', CONTEXT)], background=True)
            publish.assert_called_once_with(['jobs'])
        self.assertEqual(CoachingRecordingJob.objects.count(), 1)

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_event_schedule_keeps_manual_retry_and_future_owner_checks(self):
        now = datetime(2026, 10, 20, 9, 30, tzinfo=timezone.utc)
        future = {**EVENT, 'id': 'later', 'start': {'dateTime': '2026-10-20T11:00:00Z'},
                  'end': {'dateTime': '2026-10-20T12:00:00Z'}}
        with patch.object(clock, 'now', return_value=now):
            self.make('calendar', {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00',
                                   'end': '2026-10-21T00:00:00+00:00'})
            row = jobs.claim_job(('calendar',))
            with patch('coach_api.recordings_calendar.load_coach_calendar',
                       return_value=[EVENT, future, {**EVENT, 'id': 'cancelled', 'isCancelled': True}]):
                jobs.execute_job(row)
            row.refresh_from_db()
            self.assertEqual(row.next_run_at, now + timedelta(hours=4))
            self.assertIsNone(jobs.claim_job(('evidence',)))
            pending = CoachingRecordingJob.objects.get(context__event='later')
            self.assertEqual(pending.result, {})
            self.assertEqual(pending.next_run_at, now.replace(hour=12, minute=1))
            self.assertEqual(CoachingRecordingJob.objects.filter(kind='evidence').count(), 2)
            jobs.ensure_jobs([('evidence', CONTEXT)], refresh=True)
            self.assertEqual(jobs.claim_job(('evidence',)).context, CONTEXT)

    def test_manual_processor_reserves_aging_claims_without_losing_owner_scope(self):
        with patch.object(process,'run_one',return_value='complete') as run:
            process.Command(stdout=StringIO()).handle(limit=6,coach_email=OWNER,kind='metadata')
        self.assertEqual([call.kwargs.get('prefer_overdue',False) for call in run.call_args_list],
                         [False,False,False,False,True,False])
        self.assertTrue(all(call.kwargs['owner']==OWNER for call in run.call_args_list))
        self.assertTrue(all('not_before' not in call.kwargs for call in run.call_args_list))

    def test_automatic_bunny_discovery_keeps_cutover_scope_and_aging_slots(self):
        from coach_api import recordings_bunny as bunny
        with patch.object(bunny,'enabled',return_value=True),patch.object(api,'_coaches',return_value=[]), \
                patch.object(jobs,'run_one',return_value='complete') as run, \
                patch('curriculum_api.recording_retry.run_pending',return_value=0), \
                patch.object(bunny.CurriculumVideoImport,'objects'):
            bunny.run_pending(limit=6)
        self.assertEqual(run.call_count,6)
        self.assertTrue(all(call.args[0] == ('calendar', 'evidence', 'attendance') for call in run.call_args_list))
        self.assertTrue(all(call.kwargs['not_before'].astimezone(bunny.ZoneInfo(settings.TIME_ZONE)).date()
                            ==bunny.CUTOVER_DAY for call in run.call_args_list))
        self.assertEqual([call.kwargs.get('prefer_overdue',False) for call in run.call_args_list],
                         [False,False,False,False,True,False])

    def test_disabled_calendar_owner_is_rechecked_daily_without_provider_calls(self):
        row = self.make('calendar', {'owner':OWNER,'start':'2026-11-26T00:00:00+00:00','end':'2026-12-24T00:00:00+00:00'})
        with patch.object(api, '_coaches', return_value=[]), \
                patch('coach_api.recordings_calendar.load_coach_calendar') as read:
            self.assertEqual(jobs.run_one(('calendar',)), 'failed')
        row.refresh_from_db()
        self.assertEqual(row.error_code, 'access_revoked')
        self.assertFalse(row.retryable)
        self.assertGreater(row.next_run_at,clock.now()+timedelta(hours=23))
        read.assert_not_called()

    def test_repeated_old_lookup_keeps_saved_artifacts_and_allows_manual_retry(self):
        from coach_api.recordings_errors import TeamsMeetingUnavailable
        context = {**CONTEXT, 'end': (clock.now() - timedelta(days=60)).isoformat()}
        saved = {'event': EVENT, 'artifacts': [{'graph_artifact_id': 'saved'}], 'reports': [{'id': 'report'}]}
        row = self.make(context=context, result=saved, attempts=2, state='failed',
                        error_code='evidence_meeting_unresolved', retryable=False)
        with patch.object(jobs.delivery, 'enabled', return_value=False), \
                patch.object(jobs, 'execute_job', side_effect=TeamsMeetingUnavailable()) as read:
            self.assertEqual(jobs.run_one(('evidence',)), 'failed')
            row.refresh_from_db()
            self.assertGreater(row.next_run_at, clock.now() + timedelta(days=6, hours=23))
            self.assertEqual(row.result, saved)
            self.assertIsNone(jobs.run_one(('evidence',)))
            read.assert_called_once()
            jobs.ensure_jobs([('evidence', context)], refresh=True)
            row.refresh_from_db()
            self.assertLessEqual(row.next_run_at, clock.now())
            self.assertEqual(row.result, saved)

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_persistent_historical_failure_parks_without_erasing_evidence_or_blocking_manual_refresh(self):
        from coach_api.recordings_errors import TeamsMeetingUnavailable
        context = {**CONTEXT, 'end': (clock.now() - timedelta(days=31)).isoformat()}
        saved = {'artifacts': [{'graph_artifact_id': 'existing'}]}
        row = self.make(context=context, attempts=3, state='failed', retryable=False,
                        error_code='evidence_meeting_unresolved', result=saved)
        with patch.object(jobs, 'execute_job', side_effect=TeamsMeetingUnavailable()):
            self.assertEqual(jobs.run_one(('evidence',)), 'failed')
        row.refresh_from_db()
        self.assertEqual((row.state, row.error_code, row.result), ('failed', 'evidence_meeting_unresolved', saved))
        self.assertIsNone(row.next_run_at)
        self.assertIsNone(jobs.claim_job(('evidence',)))
        jobs.ensure_jobs([('evidence', context)], refresh=True)
        retried = jobs.claim_job(('evidence',))
        self.assertEqual((retried.key, retried.result), (row.key, saved))

    def test_recent_or_changed_failure_does_not_inherit_a_week_of_delay(self):
        from coach_api.recordings_errors import TeamsMeetingUnavailable
        for age, previous in ((1, 'evidence_meeting_unresolved'), (60, 'evidence_throttled')):
            with self.subTest(age=age):
                context = {**CONTEXT, 'end': (clock.now() - timedelta(days=age)).isoformat()}
                row = self.make(context=context, attempts=4, state='failed', error_code=previous)
                with patch.object(jobs.delivery, 'enabled', return_value=True), \
                        patch.object(jobs, 'execute_job', side_effect=TeamsMeetingUnavailable()):
                    self.assertEqual(jobs.run_one(('evidence',)), 'failed')
                row.refresh_from_db()
                self.assertLessEqual(row.next_run_at, clock.now() + timedelta(days=1))

    def test_weekly_retry_requires_a_verified_old_end_and_respects_longer_provider_wait(self):
        from coach_api.graph_transport import GraphRequestError
        now = clock.now()
        error = GraphRequestError('private', status=404, retry_after=8*jobs.delivery.DAY)
        for code in jobs.HISTORICAL_FAILURES:
            failure = {'code': code, 'retryable': False}
            with self.subTest(code=code):
                row = SimpleNamespace(kind='evidence', error_code=code, attempts=3, context={})
                self.assertEqual(jobs._failure_delay(row, failure, ValueError(), now), jobs.delivery.DAY)
                row.context['end'] = (now - timedelta(days=7)).isoformat()
                self.assertEqual(jobs._failure_delay(row, failure, ValueError(), now), 7*jobs.delivery.DAY)
                self.assertEqual(jobs._failure_delay(row, failure, error, now), 8*jobs.delivery.DAY)

    def test_missing_legacy_recovery_observes_booking_boundary_and_fresh_retries(self):
        from coach_api.recordings_errors import MissingReviewOccurrence
        now = clock.now()
        failure = {'retryable': True, 'code': 'calendar_read_failed'}
        row = SimpleNamespace(kind='review-link', key='synthetic', attempts=400, error_code='review-link_unavailable')
        error = MissingReviewOccurrence(now + timedelta(minutes=7))
        with patch.object(jobs.delivery, 'enabled', return_value=True):
            self.assertEqual(jobs._failure_delay(row, failure, error, now), 420)
            error.start = now - timedelta(minutes=1)
            self.assertEqual(jobs._failure_delay(row, failure, error, now), 14400)
            self.assertLess(jobs._failure_delay(row, failure, TimeoutError(), now), 14400)
            row.error_code = ''
            self.assertLess(jobs._failure_delay(row, failure, error, now), 14400)
        with patch.object(jobs.delivery, 'enabled', return_value=False):
            row.error_code = 'review-link_unavailable'
            self.assertLess(jobs._failure_delay(row, failure, error, now), 14400)

    def test_only_already_revoked_windows_share_an_inactive_coach_check(self):
        first = self.make('calendar', {**CONTEXT, 'event': 'first'}, next_run_at=clock.now()-timedelta(hours=4),
                          state='failed', retryable=False, error_code='access_revoked')
        other = self.make('calendar', {**CONTEXT, 'event': 'other'}, next_run_at=clock.now()+timedelta(hours=1),
                          state='failed', retryable=False, error_code='access_revoked')
        due = clock.now()+timedelta(minutes=1)
        untouched = self.make('calendar', {**CONTEXT, 'event': 'manual'}, state='queued', next_run_at=due)
        different = self.make('calendar', {**CONTEXT, 'event': 'different'}, owner_email='another@example.invalid',
                              state='failed', retryable=False, error_code='access_revoked', next_run_at=due)
        with patch.object(api, '_coaches', return_value=[]):
            self.assertEqual(jobs.run_one(('calendar',), owner=OWNER), 'failed')
        for row in (first, other, untouched, different):
            row.refresh_from_db()
        self.assertEqual(first.error_code, 'access_revoked')
        self.assertGreater(other.next_run_at, clock.now()+timedelta(hours=23))
        self.assertEqual(other.attempts, 0)
        self.assertEqual(untouched.state, 'queued')
        self.assertEqual(different.next_run_at, due)
        jobs.ensure_jobs([('calendar', first.context)], refresh=True)
        recovered = jobs.claim_job(('calendar',), owner=OWNER)
        self.assertEqual(recovered.key, first.key)
        with patch('coach_api.recordings_index.publish_calendar_index'):
            jobs.complete(recovered, {'events': []})
        other.refresh_from_db()
        different.refresh_from_db()
        self.assertEqual(other.state, 'queued')
        self.assertLessEqual(other.next_run_at, clock.now())
        self.assertEqual(different.state, 'failed')

    def test_foreign_meeting_keeps_its_access_boundary_in_the_saved_error(self):
        from coach_api.recordings_errors import ExternalMeetingTenant
        row=self.make()
        with patch.object(jobs, 'execute_job', side_effect=ExternalMeetingTenant()):
            self.assertEqual(jobs.run_one(('evidence',)), 'failed')
        row.refresh_from_db()
        self.assertEqual(row.error_code, 'evidence_external_tenant')
        self.assertFalse(row.retryable)

    def test_saved_graph_retry_honours_provider_cooldown_without_sleeping_in_the_worker(self):
        from coach_api.graph_transport import GraphRequestError
        row=self.make()
        error=GraphRequestError('private Graph detail',status=429,retry_after=7200)
        with patch.object(jobs,'execute_job',side_effect=error):
            self.assertEqual(jobs.run_one(('evidence',)), 'failed')
        row.refresh_from_db()
        self.assertGreater(row.next_run_at,clock.now()+timedelta(minutes=119))
        self.assertNotIn('private Graph detail',str(row.result))

    def test_single_pass_cli_does_not_start_daemons_that_die_with_the_command(self):
        import os
        # Exercise the production guard itself, rather than the fixture's
        # background-worker double or test-mode early return.
        with patch.object(jobs.settings, 'COACH_TEST_MODE', False), \
                patch.dict(os.environ, COACH_RECORDINGS_AUTOMATIC='true'), \
                patch.object(jobs.threading, 'Thread') as thread:
            os.environ.pop('PYTEST_CURRENT_TEST', None)
            for command in ('process_session_results','process_coaching_recordings'):
                with self.subTest(command=command), patch.object(jobs.sys, 'argv', ['manage.py',command]):
                    self.assertFalse(self.start_workers_function())
            thread.assert_not_called()

    def test_web_process_keeps_background_discovery_without_starting_real_threads(self):
        import os
        with patch.object(jobs.settings, 'COACH_TEST_MODE', False), \
                patch.dict(os.environ, COACH_RECORDINGS_AUTOMATIC='true'), \
                patch.object(jobs.sys, 'argv', ['gunicorn','config.wsgi:application']), \
                patch.object(jobs, '_threads', []), \
                patch.object(jobs.threading, 'Thread') as thread:
            os.environ.pop('PYTEST_CURRENT_TEST', None)
            self.assertTrue(self.start_workers_function())
            self.assertEqual(thread.call_count,4)
            self.assertEqual(thread.return_value.start.call_count,4)

    def test_overdue_work_drains_oldest_due_first_even_when_another_row_was_just_updated(self):
        old = self.make(context={**CONTEXT, 'event': 'oldest'}, next_run_at=clock.now()-timedelta(hours=3))
        self.make(context={**CONTEXT, 'event': 'newer'}, next_run_at=clock.now()-timedelta(hours=2))
        self.assertEqual(jobs.claim_job(('evidence',), prefer_overdue=True).key, old.key)

    def test_changed_occurrence_retains_saved_playback_and_reports_daily_recheck(self):
        from coach_api.recordings_errors import CalendarOccurrenceChanged
        artifact = {'graph_artifact_id': 'file', 'lmsBunnyRecording': {'state':'ready'}}
        row = self.make(result={'artifacts': [artifact]}, last_success_at=clock.now())
        with patch.object(jobs, 'execute_job', side_effect=CalendarOccurrenceChanged('Moved')):
            self.assertEqual(jobs.run_one(('evidence',)), 'failed')
        row.refresh_from_db()
        self.assertFalse(row.retryable)
        self.assertEqual(row.error_code, 'evidence_occurrence_changed')
        self.assertEqual(row.result['artifacts'], [artifact])
        self.assertGreater(row.next_run_at, clock.now()+timedelta(hours=23))
        self.assertEqual(jobs.source_summary(row)['readyCount'], 1)
        self.assertEqual(jobs.source_summary(row)['check']['errorCode'], 'evidence_occurrence_changed')

    def test_calendar_publishes_events_and_enqueues_ended_evidence_with_event_seed(self):
        row = self.make('calendar', {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'})
        row = jobs.claim_job(('calendar',))
        with patch('coach_api.recordings_calendar.load_coach_calendar', return_value=[EVENT]):
            jobs.execute_job(row)
        self.assertEqual(CoachingRecordingJob.objects.get(pk=row.pk).result['events'], [EVENT])
        evidence = CoachingRecordingJob.objects.get(kind='evidence')
        self.assertEqual(evidence.result['event'], EVENT)
        self.assertEqual(evidence.context, CONTEXT)

    def test_point_appointment_does_not_block_real_occurrences_or_claim_full_coverage(self):
        context = {'owner': OWNER, 'start': '2026-10-01T00:00:00+00:00', 'end': '2026-11-01T00:00:00+00:00'}
        row = self.make('calendar', context, attempts=1850, state='failed', error_code='calendar_read_failed')
        point = {**EVENT, 'id': 'point', 'end': {'dateTime': '2026-10-20T10:00:00+01:00'}}
        with patch('coach_api.recordings_calendar.load_coach_calendar', side_effect=[[point, EVENT], [EVENT]]):
            self.assertEqual(jobs.run_one(('calendar',)), 'complete')
            row.refresh_from_db()
            self.assertEqual(row.result, {'events': [EVENT], 'invalidEvents': 1})
            self.assertEqual((row.state, row.attempts, row.error_code), ('idle', 0, 'calendar_incomplete'))
            self.assertEqual(CoachingCalendarMeeting.objects.get().event['id'], EVENT['id'])
            self.assertEqual(CoachingRecordingJob.objects.get(kind='evidence').context, CONTEXT)
            jobs.ensure_jobs([('calendar', context)], refresh=True)
            row.refresh_from_db()
            self.assertEqual(row.error_code, 'calendar_incomplete')
            self.assertEqual(jobs.run_one(('calendar',)), 'complete')
            row.refresh_from_db()
            self.assertEqual(row.error_code, '')
            self.assertEqual(row.result, {'events': [EVENT]})

    def test_only_point_appointments_keep_previous_snapshot_and_index(self):
        row = self.saved_calendar()
        jobs.ensure_jobs([('calendar', row.context)], refresh=True)
        point = {**EVENT, 'id': 'point', 'end': EVENT['start']}
        with patch('coach_api.recordings_calendar.load_coach_calendar', return_value=[point]):
            before = clock.now()
            self.assertEqual(jobs.run_one(('calendar',)), 'failed')
        row.refresh_from_db()
        self.assertEqual(row.result, {'events': [EVENT]})
        self.assertEqual(row.error_code, 'calendar_incomplete')
        self.assertGreaterEqual(row.next_run_at, before + timedelta(hours=4))
        self.assertEqual(CoachingCalendarMeeting.objects.get().event['id'], EVENT['id'])
        self.assertFalse(CoachingRecordingJob.objects.filter(kind='evidence').exists())

    def test_old_generic_failures_back_off_only_if_repeated_and_observe_provider_hints(self):
        from .graph_transport import GraphRequestError
        now = clock.now()
        with patch.object(jobs.delivery, 'enabled', return_value=True):
            for kind, code in [('calendar', 'calendar_read_failed'), ('evidence', 'evidence_unavailable')]:
                failure = dict(code=code, retryable=True)
                row = SimpleNamespace(kind=kind, key='synthetic', attempts=1800, error_code=code,
                                      context={'end': (now-timedelta(days=31)).isoformat()})
                self.assertEqual(jobs._failure_delay(row, failure, RuntimeError(), now), 14400)
                paused = GraphRequestError('slow', status=503, retry_after=20000)
                self.assertEqual(jobs._failure_delay(row, failure, paused, now), 20000)
                row.error_code = ''
                self.assertLess(jobs._failure_delay(row, failure, RuntimeError(), now), 14400)
                row.error_code = code
                row.context['end'] = now.isoformat()
                self.assertLess(jobs._failure_delay(row, failure, RuntimeError(), now), 14400)

    def test_reversed_interval_still_rejects_a_bad_snapshot_and_keeps_the_last_good_one(self):
        row = self.saved_calendar()
        jobs.ensure_jobs([('calendar', row.context)], refresh=True)
        reversed_event = {**EVENT, 'id': 'bad', 'start': EVENT['end'], 'end': EVENT['start']}
        with patch('coach_api.recordings_calendar.load_coach_calendar', return_value=[reversed_event]):
            self.assertEqual(jobs.run_one(('calendar',)), 'failed')
        row.refresh_from_db()
        self.assertEqual(row.result, {'events': [EVENT]})
        self.assertEqual(CoachingCalendarMeeting.objects.get().event['id'], EVENT['id'])

    def test_started_calendar_occurrence_is_discovered_before_its_scheduled_end(self):
        now = datetime(2026, 10, 20, 9, 30, tzinfo=timezone.utc)
        future = {**EVENT, 'id':'future', 'start':{'dateTime':'2026-10-20T11:00:00Z'},
                  'end':{'dateTime':'2026-10-20T12:00:00Z'}}
        with patch.object(jobs.timezone, 'now', return_value=now):
            self.make('calendar', {'owner':OWNER, 'start':'2026-10-20T00:00:00+00:00', 'end':'2026-10-21T00:00:00+00:00'})
            row = jobs.claim_job(('calendar',))
            with patch('coach_api.recordings_calendar.load_coach_calendar', return_value=[EVENT, future, {**EVENT,'id':'cancelled','isCancelled':True}]):
                jobs.execute_job(row)
        self.assertEqual(CoachingRecordingJob.objects.filter(kind='evidence').count(), 1)
        self.assertEqual(CoachingRecordingJob.objects.get(kind='evidence').context, CONTEXT)

    def test_opened_started_occurrence_queues_one_discovery_and_attendance_before_scheduled_end(self):
        from .recordings_calendar_media import calendar_record
        record = calendar_record(CONTEXT)
        with patch.object(jobs.timezone, 'now', return_value=datetime(2026,10,20,9,30,tzinfo=timezone.utc)):
            for _ in range(2):
                self.assertIsNotNone(jobs.source_details(record, discover=True))
                self.assertIsNotNone(jobs.queue_attendance(record))
        self.assertEqual(CoachingRecordingJob.objects.filter(kind='evidence').count(),1)
        self.assertEqual(CoachingRecordingJob.objects.filter(kind='attendance').count(),1)
        self.assertEqual(CoachingRecordingJob.objects.get(kind='evidence').context,CONTEXT)
        with patch.object(jobs.timezone, 'now', return_value=datetime(2026,10,20,8,59,tzinfo=timezone.utc)):
            future = calendar_record({**CONTEXT,'event':'not-started'})
            self.assertIsNone(jobs.source_details(future, discover=True))
            self.assertIsNone(jobs.queue_attendance(future))
        self.assertEqual(CoachingRecordingJob.objects.count(),2)

    def test_successful_calendar_publishes_index_in_the_same_generation(self):
        context = {'owner': OWNER, 'start': '2026-10-01T00:00:00+00:00', 'end': '2026-11-01T00:00:00+00:00'}
        self.make('calendar', context)
        row = jobs.claim_job(('calendar',))
        with patch('coach_api.recordings_calendar.load_coach_calendar', return_value=[EVENT]):
            jobs.execute_job(row)
        saved = CoachingRecordingJob.objects.get(pk=row.pk)
        projection = CoachingCalendarIndex.objects.get(pk=row.pk)
        self.assertEqual(projection.source_success_at, saved.last_success_at)
        self.assertEqual(projection.event_count, 1)
        self.assertEqual(CoachingCalendarMeeting.objects.get().event['id'], EVENT['id'])

    def test_index_failure_rolls_back_calendar_success_and_retains_previous_snapshot(self):
        row = self.make('calendar', {'owner': OWNER, 'start': '2026-10-01T00:00:00+00:00', 'end': '2026-11-01T00:00:00+00:00'},
                        result={'events': [EVENT]})
        row = jobs.claim_job(('calendar',))
        with patch('coach_api.recordings_index.publish_calendar_index', side_effect=RuntimeError('Index unavailable')):
            with self.assertRaises(RuntimeError):
                jobs.complete(row, {'events': []})
        saved = CoachingRecordingJob.objects.get(pk=row.pk)
        self.assertEqual(saved.result, {'events': [EVENT]})
        self.assertEqual(saved.state, 'running')
        self.assertIsNone(saved.last_success_at)

    def test_stale_calendar_claim_cannot_replace_a_successful_index(self):
        self.make('calendar', {'owner': OWNER, 'start': '2026-10-01T00:00:00+00:00', 'end': '2026-11-01T00:00:00+00:00'})
        stale = jobs.claim_job(('calendar',))
        current = jobs.claim_job(('calendar',))
        self.assertIsNone(current)
        self.assertEqual(jobs.complete(stale, {'events': [EVENT]}), 1)
        with patch('coach_api.recordings_index.publish_calendar_index') as publish:
            self.assertEqual(jobs.complete(stale, {'events': []}), 0)
        publish.assert_not_called()
        self.assertEqual(CoachingCalendarIndex.objects.get().event_count, 1)

    def test_indexed_month_reads_only_selected_day_without_legacy_json(self):
        from coach_api.recordings_index import publish_calendar_index
        context = {'owner': OWNER, 'start': '2026-10-01T00:00:00+00:00', 'end': '2026-11-01T00:00:00+00:00'}
        stamp = clock.now()
        row = self.make('calendar', context, result={'events': [EVENT]}, state='idle', last_success_at=stamp,
                        next_run_at=stamp+timedelta(hours=1))
        publish_calendar_index(row.key, context, [EVENT], stamp)
        with patch.object(jobs, 'cached_results', side_effect=AssertionError('Legacy source JSON must not be loaded')):
            result = jobs.calendar_snapshots([{'email': OWNER}], datetime(2026,10,21,tzinfo=timezone.utc),
                                            datetime(2026,10,22,tzinfo=timezone.utc))
        self.assertEqual(result[0]['events'], [])
        self.assertFalse(result[0]['pending'])

    def test_provider_failure_retains_index_and_reports_the_error_with_saved_events(self):
        context = {'owner': OWNER, 'start': '2026-10-01T00:00:00+00:00', 'end': '2026-11-01T00:00:00+00:00'}
        self.make('calendar', context)
        self.assertEqual(jobs.complete(jobs.claim_job(('calendar',)), {'events': [EVENT]}, seconds=300), 1)
        stamp = CoachingCalendarIndex.objects.get().source_success_at
        CoachingRecordingJob.objects.filter(kind='calendar').update(next_run_at=clock.now()-timedelta(seconds=1))
        with patch('coach_api.recordings_calendar.load_coach_calendar', side_effect=RuntimeError('Provider unavailable')):
            self.assertEqual(jobs.run_one(('calendar',)), 'failed')
        snapshot = jobs.calendar_snapshots([{'email': OWNER}], datetime(2026,10,20,tzinfo=timezone.utc),
                                          datetime(2026,10,21,tzinfo=timezone.utc))[0]
        self.assertEqual(snapshot['events'][0]['id'], EVENT['id'])
        self.assertIsNotNone(snapshot['error'])
        self.assertEqual(CoachingCalendarIndex.objects.get().source_success_at, stamp)

    def test_saved_month_serves_a_day_without_creating_or_fetching_another_calendar(self):
        month = {'owner': OWNER, 'start': '2026-10-01T00:00:00+00:00', 'end': '2026-11-01T00:00:00+00:00'}
        self.make('calendar', month, result={'events': [EVENT]}, state='idle', last_success_at=clock.now(), next_run_at=clock.now()+timedelta(hours=1))
        result = jobs.calendar_snapshots([{'email': OWNER}], datetime(2026,10,20,tzinfo=timezone.utc), datetime(2026,10,21,tzinfo=timezone.utc))
        self.assertEqual(result[0]['events'], [EVENT])
        self.assertFalse(result[0]['pending'])
        self.assertEqual(CoachingRecordingJob.objects.filter(kind='calendar').count(), 1)

    def test_verified_source_is_not_download_probed_again_inside_twenty_four_hours(self):
        artifact = {'graph_artifact_id': 'file', 'sourceAvailable': True, 'sourceCheckedAt': clock.now().isoformat()}
        self.make(result={'event': EVENT, 'artifacts': [artifact]})
        row = jobs.claim_job(('evidence',))
        with patch.object(sync, 'fetch_recordings', return_value=('users/coach/onlineMeetings/meeting', OWNER, [{'graph_artifact_id': 'file'}])), \
                patch.object(transport, 'recording_accessible') as probe, patch.object(sync, 'fetch_attendance') as attendance:
            jobs.execute_job(row)
        probe.assert_not_called()
        attendance.assert_not_called()
        self.assertEqual(jobs.source_summary(CoachingRecordingJob.objects.get(pk=row.pk))['readyCount'], 1)

    def test_verified_recent_evidence_queues_one_independent_attendance_job_without_a_drawer(self):
        context = {**CONTEXT, 'start': '2026-12-01T09:00:00+00:00', 'end': '2026-12-01T10:00:00+00:00'}
        self.make(context=context)
        artifact = {'graph_artifact_id': 'file', 'sourceAvailable': True}
        with patch.object(sync, 'fetch_recordings', return_value=('users/coach/onlineMeetings/meeting', OWNER, [artifact])), \
                patch.object(transport, 'recording_accessible', return_value=True), \
                patch.object(sync, 'fetch_attendance') as attendance:
            for _ in range(2):
                CoachingRecordingJob.objects.filter(kind='evidence').update(next_run_at=clock.now())
                jobs.execute_job(jobs.claim_job(('evidence',)))
        attendance.assert_not_called()
        rows = list(CoachingRecordingJob.objects.filter(kind='attendance'))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].context, context)
        self.assertEqual(rows[0].owner_email, OWNER)
        self.assertEqual(rows[0].state, 'idle')
        self.assertIsNone(rows[0].last_success_at)
        self.assertFalse(CoachingRecordingJob.objects.exclude(owner_email=OWNER).exists())

    def test_history_reconciliation_respects_end_time_and_preserves_daily_archive(self):
        now = clock.now()
        with patch.object(jobs.timezone, 'now', return_value=now):
            for hours, evidence, missing, found in (
                    (-1, 300, 300, 3600), (47, 300, 300, 3600),
                    (48, 14400, 14400, 14400), (167, 14400, 14400, 14400),
                    (168, 86400, 14400, 14400)):
                context = {**CONTEXT, 'end': (now - timedelta(hours=hours)).isoformat()}
                self.assertEqual(jobs._history_delay(context), evidence)
                self.assertEqual(jobs._history_delay(context, attendance=True), missing)
                self.assertEqual(jobs._history_delay(context, attendance=True, has_reports=True), found)

    def run_due(self, job, when):
        with patch.object(jobs.timezone, 'now', return_value=when):
            claimed = jobs.claim_job((job.kind,))
            self.assertEqual(claimed.pk, job.pk)
            jobs.execute_job(claimed)
        job.refresh_from_db()
        return job.next_run_at

    @patch.object(jobs.delivery, 'enabled', return_value=True)
    def test_empty_archive_needs_two_verified_reads_and_manual_refresh_wins(self, _enabled):
        now = datetime.fromisoformat(CONTEXT['end']) + timedelta(days=29)
        day = timedelta(days=1)
        job = self.make(next_run_at=now)
        with patch.object(sync, 'fetch_recordings', return_value=('base', OWNER, [])) as read:
            self.assertEqual(self.run_due(job, now), now + day)
            self.assertEqual(self.run_due(job, now + day), now + 8 * day)
            with patch.object(jobs.timezone, 'now', return_value=now + 2 * day):
                self.assertIsNone(jobs.claim_job(('evidence',)))
                jobs.ensure_jobs([('evidence', CONTEXT)], refresh=True)
            self.assertEqual(self.run_due(job, now + 2 * day), now + 3 * day)
            read.return_value = ('different-base', OWNER, [])
            self.assertEqual(self.run_due(job, now + 3 * day), now + 4 * day)
            self.assertEqual(read.call_count, 4)

    @patch.object(jobs.delivery, 'enabled', return_value=True)
    def test_old_appointment_gaining_teams_clears_marker_and_wakes_attendance(self, _enabled):
        now = datetime.fromisoformat(CONTEXT['end']) + timedelta(days=40)
        day = timedelta(days=1)
        job = self.make(next_run_at=now)
        with patch.object(sync, 'fetch_recordings', side_effect=sync.CalendarMeetingWithoutTeams):
            self.assertEqual(self.run_due(job, now), now + day)
            self.assertEqual(self.run_due(job, now + day), now + 8 * day)
        waiting = self.make('attendance', state='idle', result={}, next_run_at=now + 9 * day)
        with patch.object(sync, 'fetch_recordings', return_value=('base', OWNER, [])):
            self.assertEqual(self.run_due(job, now + 8 * day), now + 9 * day)
        self.assertNotIn('noTeams', job.result)
        waiting.refresh_from_db()
        self.assertEqual(waiting.next_run_at, now + 8 * day)

    @patch.object(jobs.delivery, 'enabled', return_value=True)
    def test_changed_and_incomplete_archive_calendars_do_not_back_off(self, _enabled):
        now = datetime.fromisoformat(CONTEXT['end']) + timedelta(days=40)
        day = timedelta(days=1)
        job = self.make('calendar', {k: v for k, v in CONTEXT.items() if k != 'event'}, next_run_at=now)
        with patch('coach_api.recordings_calendar.load_coach_calendar', return_value=[]) as read:
            self.assertEqual(self.run_due(job, now), now + day)
            self.assertEqual(self.run_due(job, now + day), now + 8 * day)
            read.return_value = [EVENT]
            self.assertEqual(self.run_due(job, now + 8 * day), now + 9 * day)
            read.return_value = [EVENT, {**EVENT, 'id': 'point', 'end': EVENT['start']}]
            for offset in (9, 10):
                self.assertEqual(self.run_due(job, now + offset * day), now + (offset + 1) * day)
                self.assertEqual(job.error_code, 'calendar_incomplete')

    @patch.object(jobs.delivery, 'enabled', return_value=True)
    def test_archive_attendance_compares_same_meeting_only_after_storage(self, _enabled):
        now = datetime.fromisoformat(CONTEXT['end']) + timedelta(days=40)
        day = timedelta(days=1)
        source = self.make(result={'base': 'first', 'artifacts': []})
        job = self.make('attendance', next_run_at=now)
        with patch.object(sync, 'fetch_attendance', return_value=[]) as read, \
                patch.object(views, 'persist_coach_meeting_snapshots', return_value={'stored': True}) as save:
            self.assertEqual(self.run_due(job, now), now + day)
            self.assertEqual(self.run_due(job, now + day), now + 8 * day)
            CoachingRecordingJob.objects.filter(pk=source.pk).update(result={'base': 'second', 'artifacts': []})
            self.assertEqual(self.run_due(job, now + 8 * day), now + 9 * day)
            read.assert_called_with(CONTEXT, 'second')
            self.assertEqual(save.call_count, 3)
            save.return_value = {'stored': False}
            with self.assertRaisesRegex(RuntimeError, 'could not be saved'):
                self.run_due(job, now + 9 * day)
            job.refresh_from_db()
            self.assertEqual(job.last_success_at, now + 8 * day)

    @patch.object(jobs.delivery, 'enabled', return_value=True)
    def test_current_missing_and_settled_evidence_keep_existing_deadlines(self, _enabled):
        now = datetime.fromisoformat(CONTEXT['end']) + timedelta(days=3)
        job = self.make(next_run_at=now)
        with patch.object(sync, 'fetch_recordings', return_value=('base', OWNER, [])) as read, \
                patch.object(transport, 'recording_accessible', return_value=True):
            self.assertEqual(self.run_due(job, now), now + timedelta(hours=4))
            self.assertEqual(self.run_due(job, now + timedelta(hours=4)), now + timedelta(hours=8))
            read.return_value = ('base', OWNER, [{'graph_artifact_id': 'verified'}])
            self.assertIsNone(self.run_due(job, now + timedelta(hours=8)))
            self.assertTrue(job.result['artifacts'][0]['sourceAvailable'])

    def test_historical_attendance_saves_before_deferring_and_manual_retry_still_works(self):
        now = clock.now()
        context = {**CONTEXT, 'start': (now - timedelta(hours=51)).isoformat(),
                   'end': (now - timedelta(hours=50)).isoformat()}
        self.make(context=context, result={'base': 'users/coach/onlineMeetings/meeting', 'artifacts': []})
        job = self.make('attendance', context, next_run_at=now)
        with patch.object(sync, 'fetch_attendance', return_value=[]), \
                patch.object(views, 'persist_coach_meeting_snapshots', return_value={'stored': True}) as save, \
                patch.object(jobs.timezone, 'now', return_value=now):
            jobs.execute_job(jobs.claim_job(('attendance',)))
            job.refresh_from_db()
            save.assert_called_once()
            self.assertEqual(job.next_run_at, now + timedelta(hours=4))
            self.assertIsNone(jobs.claim_job(('attendance',)))
            jobs.ensure_jobs([('attendance', context)], refresh=True)
            self.assertEqual(jobs.claim_job(('attendance',)).pk, job.pk)

    def test_failed_evidence_pauses_attendance_and_recovery_without_video_wakes_one_waiter(self):
        now = clock.now()
        context = {**CONTEXT, 'start': '2026-12-01T09:00:00+00:00', 'end': '2026-12-01T10:00:00+00:00'}
        source = self.make(context=context, state='failed', retryable=False, error_code='evidence_external_tenant',
                           next_run_at=now + timedelta(hours=12))
        waiting = self.make('attendance', context, next_run_at=now)
        other = self.make('attendance', {**context, 'event': 'other'}, state='idle',
                          result={}, next_run_at=now + timedelta(hours=2))
        with patch.object(jobs.timezone, 'now', return_value=now), patch.object(sync, 'fetch_attendance') as read:
            jobs.execute_job(jobs.claim_job(('attendance',)))
            waiting.refresh_from_db()
            source.refresh_from_db()
            read.assert_not_called()
            self.assertEqual(waiting.next_run_at, now + timedelta(hours=4))
            self.assertEqual(source.state, 'failed')
            self.assertEqual(source.next_run_at, now + timedelta(hours=12))
            self.assertIsNone(jobs.claim_job(('attendance',)))
            jobs.ensure_jobs([('evidence', context)], refresh=True)
            with patch.object(sync, 'fetch_recordings', return_value=('users/coach/onlineMeetings/meeting', OWNER, [])):
                jobs.execute_job(jobs.claim_job(('evidence',)))
            waiting.refresh_from_db()
            other.refresh_from_db()
            self.assertEqual(waiting.next_run_at, now)
            self.assertEqual(other.next_run_at, now + timedelta(hours=2))
            self.assertEqual(jobs.claim_job(('attendance',)).key, waiting.pk)

    def test_queued_or_transient_evidence_still_rechecks_quickly_and_manual_refresh_wins(self):
        now = clock.now()
        with patch.object(jobs.timezone, 'now', return_value=now):
            for index, (state, retryable, delay) in enumerate([
                    ('queued', True, 30), ('failed', True, 30), ('failed', False, 14400)]):
                context = {**CONTEXT, 'event': str(index)}
                self.make(context=context, state=state, retryable=retryable)
                row = self.make('attendance', context, next_run_at=now)
                jobs.execute_job(jobs.claim_job(('attendance',)))
                row.refresh_from_db()
                self.assertEqual(row.next_run_at, now + timedelta(seconds=delay))
            jobs.ensure_jobs([('attendance', context)], refresh=True)
            self.assertEqual(jobs.claim_job(('attendance',)).pk, row.pk)

    def test_late_recording_wakes_only_matching_idle_attendance_once(self):
        context = {**CONTEXT, 'start': '2026-12-01T09:00:00+00:00', 'end': '2026-12-01T10:00:00+00:00'}
        self.make(context=context)
        future = clock.now() + timedelta(hours=4)
        match = self.make('attendance', context, state='idle', next_run_at=future)
        other = self.make('attendance', {**context, 'event': 'other'}, state='idle', next_run_at=future)
        with patch.object(sync, 'fetch_recordings') as fetch, patch.object(transport, 'recording_accessible', return_value=True):
            for part, state, wake in [('one', 'idle', True), ('one', 'idle', False),
                                      ('two', 'failed', False), ('three', 'running', False)]:
                CoachingRecordingJob.objects.filter(pk=match.pk).update(state=state, next_run_at=future)
                CoachingRecordingJob.objects.filter(kind='evidence').update(next_run_at=clock.now())
                fetch.return_value = ('users/coach/onlineMeetings/meeting', OWNER, [{'graph_artifact_id': part}])
                jobs.execute_job(jobs.claim_job(('evidence',)))
                match.refresh_from_db()
                other.refresh_from_db()
                self.assertEqual(match.next_run_at <= clock.now(), wake)
                self.assertEqual(match.state, state)
                self.assertEqual(other.next_run_at, future)

    def test_automatic_attendance_cannot_take_foreground_recording_discovery_priority(self):
        jobs.ensure_jobs([('attendance', CONTEXT)], background=True)
        evidence = self.make(context={**CONTEXT, 'event': 'new-recording'})
        self.assertEqual(jobs.claim_job(('calendar', 'evidence', 'attendance')).key, evidence.key)
        self.assertEqual(jobs.claim_job(('attendance',)).kind, 'attendance')

    def test_access_denial_retains_evidence_and_automatically_probes_recovery_with_bounded_backoff(self):
        from urllib.error import HTTPError
        now = clock.now()
        for kind in ('evidence', 'attendance'):
            for attempts, seconds in ((0, 300), (1, 600), (8, 3600)):
                CoachingRecordingJob.objects.all().delete()
                self.make(kind=kind, attempts=attempts, next_run_at=now, result={'retained': 'synthetic-evidence'})
                with patch.object(jobs, 'execute_job', side_effect=HTTPError('https://graph.microsoft.com/private', 403, 'Forbidden', {}, None)), \
                        patch.object(jobs.timezone, 'now', return_value=now):
                    self.assertEqual(jobs.run_one((kind,)), 'failed')
                row = CoachingRecordingJob.objects.get()
                self.assertEqual(row.next_run_at, now + timedelta(seconds=seconds))
                self.assertFalse(row.retryable)
                self.assertEqual(row.result, {'retained': 'synthetic-evidence'})
                self.assertEqual(row.error_code, 'evidence_access_denied' if kind == 'evidence' else 'attendance_unavailable')

    def test_only_an_opened_meeting_queues_attendance_and_failure_cannot_clear_ready_recording(self):
        self.make(result={'event': EVENT, 'base': 'users/coach/onlineMeetings/meeting', 'artifacts': [{'graph_artifact_id': 'file', 'sourceAvailable': True}]})
        self.assertFalse(CoachingRecordingJob.objects.filter(kind='attendance').exists())
        record = SimpleNamespace(owner_email=OWNER, graph_event_id='event', calendar_window=(datetime.fromisoformat(CONTEXT['start']), datetime.fromisoformat(CONTEXT['end'])))
        for _ in range(2):
            jobs.queue_attendance(record)
        self.assertEqual(CoachingRecordingJob.objects.filter(kind='attendance').count(), 1)
        with patch.object(sync, 'fetch_attendance', side_effect=RuntimeError('Report unavailable')), \
                patch.object(views, 'persist_coach_meeting_snapshots') as persist:
            self.assertEqual(jobs.run_one(('attendance',)), 'failed')
        persist.assert_not_called()
        self.assertEqual(jobs.source_summary(jobs.source_details(record))['readyCount'], 1)

    def test_on_demand_attendance_persists_actual_reports_only_after_success(self):
        artifact = {'graph_artifact_id': 'file', 'sourceAvailable': True}
        self.make(result={'base': 'users/coach/onlineMeetings/meeting', 'organizer': OWNER, 'artifacts': [artifact]})
        self.make('attendance')
        report = {'id': 'actual', 'records': [{'id': 'person', 'displayName': 'Reported Participant', 'totalAttendanceSeconds': 60}]}
        with patch.object(sync, 'fetch_attendance', return_value=[report]) as read, \
                patch.object(views, 'persist_coach_meeting_snapshots', return_value={'stored': True}) as persist:
            self.assertEqual(jobs.run_one(('attendance',)), 'complete')
        read.assert_called_once_with(CONTEXT, 'users/coach/onlineMeetings/meeting')
        self.assertEqual(persist.call_args.kwargs['artifacts'], [artifact])
        self.assertEqual(persist.call_args.kwargs['attendance_reports'], [report])
        self.assertEqual(persist.call_args.kwargs['attendance_tracker']['tracker'][0]['status'], 'attended')

    def test_calendar_is_not_published_idle_before_evidence_jobs_exist(self):
        self.make('calendar', {'owner': OWNER, 'start': '2026-10-20T00:00:00+00:00', 'end': '2026-10-21T00:00:00+00:00'})
        row = jobs.claim_job(('calendar',))
        original = jobs.ensure_jobs
        def enqueue(items, **kwargs):
            self.assertEqual(CoachingRecordingJob.objects.get(pk=row.pk).state, 'running')
            return original(items, **kwargs)
        with patch('coach_api.recordings_calendar.load_coach_calendar', return_value=[EVENT]), \
                patch.object(jobs, 'ensure_jobs', side_effect=enqueue):
            jobs.execute_job(row)
        self.assertEqual(CoachingRecordingJob.objects.get(pk=row.pk).state, 'idle')

    def test_evidence_is_ready_from_microsoft_without_creating_any_archive_job_or_booking(self):
        self.make()
        row = jobs.claim_job(('evidence',))
        artifact = {'graph_artifact_id': 'file', 'created_datetime': CONTEXT['start'], 'end_datetime': CONTEXT['end']}
        with patch.object(sync, 'fetch_recordings', return_value=('users/coach/onlineMeetings/meeting', OWNER, [artifact])), \
                patch.object(transport, 'recording_accessible', return_value=True), \
                patch.object(views, 'persist_coach_meeting_snapshots', return_value={'stored': True}) as persist:
            jobs.execute_job(row)
        saved = CoachingRecordingJob.objects.get(pk=row.pk)
        media = jobs.source_summary(saved)
        self.assertEqual(media['readyCount'], 1)
        self.assertEqual(media['recordings'][0]['source'], 'microsoft')
        self.assertNotIn('archiveState', media['recordings'][0])
        persist.assert_not_called()
        self.assertFalse(CoachingRecordingJob.objects.filter(kind='archive').exists())

    def test_unreadable_content_is_not_ready_and_no_archive_is_scheduled(self):
        self.make()
        row = jobs.claim_job(('evidence',))
        with patch.object(sync, 'fetch_recordings', return_value=('users/coach/onlineMeetings/meeting', OWNER, [{'graph_artifact_id': 'file'}])), \
                patch.object(transport, 'recording_accessible', side_effect=RuntimeError()), \
                patch.object(views, 'persist_coach_meeting_snapshots', return_value={'stored': True}):
            jobs.execute_job(row)
        media = jobs.source_summary(CoachingRecordingJob.objects.get(pk=row.pk))
        self.assertEqual(media['readyCount'], 0)
        self.assertFalse(CoachingRecordingJob.objects.filter(kind='archive').exists())

    def test_source_availability_alone_determines_ready_and_azure_fields_are_never_emitted(self):
        job = SimpleNamespace(result={'artifacts': [{'graph_artifact_id': 'file', 'sourceAvailable': True}]}, error_code='')
        for available in (True, False):
            job.result['artifacts'][0]['sourceAvailable'] = available
            media = jobs.source_summary(job)
            self.assertEqual(media['readyCount'], int(available))
            self.assertEqual(media['recordings'][0]['source'], 'microsoft')
            self.assertNotIn('archiveState', media['recordings'][0])

    def test_archive_only_processor_exits_before_attempting_any_job(self):
        with patch.object(process, 'run_one') as run:
            with self.assertRaisesRegex(CommandError, 'SharePoint only'):
                process.Command(stdout=StringIO()).handle(limit=5, coach_email=OWNER, kind='archive')
        run.assert_not_called()

    def test_all_processor_processes_only_metadata_even_with_old_archive_rows(self):
        with patch.object(process, 'run_one', return_value=None) as run:
            process.Command(stdout=StringIO()).handle(limit=5, coach_email=OWNER, kind='all')
        run.assert_called_once_with(('calendar', 'evidence', 'attendance', 'review-evidence'), owner=OWNER)

    def test_native_booking_looks_up_the_same_microsoft_occurrence_job(self):
        source = self.make()
        record = SimpleNamespace(owner_email=OWNER, graph_event_id='event', calendar_window=(
            datetime.fromisoformat(CONTEXT['start']), datetime.fromisoformat(CONTEXT['end'])))
        self.assertEqual(jobs.source_details(record).key, source.key)

    def test_failed_job_retains_previous_success_and_backoff_instead_of_empty_success(self):
        self.make(result={'artifacts': [{'graph_artifact_id': 'file', 'sourceAvailable': True}]}, last_success_at=clock.now())
        with patch.object(jobs, 'execute_job', side_effect=RuntimeError('Provider body must not be stored')):
            self.assertTrue(jobs.run_one())
        row = CoachingRecordingJob.objects.get()
        self.assertEqual(row.state, 'failed')
        self.assertEqual(row.error_code, 'evidence_unavailable')
        self.assertIn('artifacts', row.result)
        self.assertGreater(row.next_run_at, clock.now())
        self.assertIsNone(jobs.claim_job(('evidence',)))

    def test_revoked_owner_cannot_trigger_provider_or_upload(self):
        row = self.make()
        with patch.object(api, '_coaches', return_value=[]), patch.object(sync, 'fetch_recordings') as read:
            with self.assertRaises(PermissionError):
                jobs.execute_job(row)
        read.assert_not_called()

    def test_calendar_projection_reads_files_without_returning_participant_reports(self):
        self.make(result={'artifacts': [{'graph_artifact_id': 'file', 'sourceAvailable': True}],
                          'reports': [{'private': 'Actual participant data'}]}, last_success_at=clock.now())
        result = jobs.evidence_jobs([CONTEXT])
        row = next(iter(result.values()))
        self.assertEqual(row.result['artifacts'][0]['graph_artifact_id'], 'file')
        self.assertNotIn('reports', row.result)

    def test_snapshot_cache_reads_large_json_once_and_invalidates_on_new_success(self):
        saved = self.make(result={'artifacts': [{'graph_artifact_id': 'one', 'sourceAvailable': True}]}, last_success_at=clock.now())
        statements = []
        def count(execute, sql, params, many, context):
            statements.append(sql)
            return execute(sql, params, many, context)
        with connections[self.alias].execute_wrapper(count):
            first = jobs.evidence_jobs([CONTEXT])
            statements.clear()
            second = jobs.evidence_jobs([CONTEXT])
        self.assertEqual(len(statements), 1)
        self.assertNotIn('"result"', statements[0])
        self.assertEqual(next(iter(first.values())).result, next(iter(second.values())).result)
        CoachingRecordingJob.objects.filter(pk=saved.pk).update(result={'artifacts': [{'graph_artifact_id': 'two'}]}, last_success_at=clock.now()+timedelta(seconds=1))
        self.assertEqual(next(iter(jobs.evidence_jobs([CONTEXT]).values())).result['artifacts'][0]['graph_artifact_id'], 'two')

    def test_scheduler_command_exits_unsuccessfully_when_a_job_fails(self):
        with patch.object(process, 'run_one', side_effect=['failed', None]):
            with self.assertRaisesRegex(CommandError, 'Some coaching recording jobs failed'):
                process.Command(stdout=StringIO()).handle(limit=10, coach_email=OWNER, kind='metadata')
