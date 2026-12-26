"""Isolated worker, clock and binding checks. No real services or secrets."""
from datetime import datetime, timezone
import json
import os
import threading
from unittest import TestCase
from unittest.mock import Mock, patch, MagicMock
from zoneinfo import ZoneInfo

from curriculum_api import calendar_delivery, calendar_moves
from curriculum_api.teams_cancellation_checks import CalendarStateError, cancellation_plan
from . import graph_delivery as delivery, graph_wakeup
from .graph_transport import GraphRequestError
from .management.commands.graph_worker_report import counters


class WorkerTests(TestCase):
    def test_throttle_stops_background_requests_and_recovers_with_one_probe(self):
        with patch.dict(os.environ, LMS_GRAPH_RECONCILE='true'), patch.object(
                delivery, '_provider', delivery.ProviderGate()), patch.object(delivery, 'monotonic', return_value=1) as clock:
            with delivery.job_scope('review-session', 'synthetic'):
                delivery.provider_response(429, 150)
            delivery.check_provider()  # An ordinary UI request has no background scope.
            with delivery.job_scope('attendance', 'different'):
                with self.assertRaises(GraphRequestError) as blocked:
                    delivery.check_provider()
                self.assertEqual(blocked.exception.retry_after, 150)
                clock.return_value = 152
                delivery.check_provider()
                with self.assertRaises(GraphRequestError):
                    delivery.check_provider()
                delivery.provider_response(200)
                delivery.check_provider()

    def test_permissions_are_local_and_repeated_outages_open_the_gate(self):
        gate = delivery.ProviderGate()
        for status in [403, 404]*4 + [503, 0]:
            gate.observe(status)
            gate.check()
        gate.observe(500)
        with self.assertRaises(GraphRequestError):
            gate.check()

    def test_signals_are_coalesced_and_only_publish_after_commit(self):
        callbacks = []
        with patch.object(graph_wakeup, 'enabled', return_value=True), patch.object(
                graph_wakeup.transaction, 'on_commit', side_effect=callbacks.append), patch.object(
                graph_wakeup, '_publish') as publish:
            with graph_wakeup.batch():
                for _ in range(100):
                    graph_wakeup.notify('session')
                graph_wakeup.notify('coach')
            publish.assert_not_called()
            self.assertEqual(len(callbacks), 1)
            callbacks.pop()()
            publish.assert_called_once_with(['coach', 'session'])
            with self.assertRaises(ValueError), graph_wakeup.batch():
                graph_wakeup.notify('jobs')
                raise ValueError()
            self.assertEqual(callbacks, [])

    def test_listener_catches_up_and_receives_signal_without_polling_graph(self):
        callback = Mock()
        listener = graph_wakeup.Listener(coach=callback)
        redis = MagicMock()
        stream = redis.__enter__.return_value.pubsub.return_value.__enter__.return_value
        def messages():
            yield {'type':'subscribe', 'data':1}
            self.assertTrue(listener.connected.is_set())
            listener.close()
            yield {'type':'message', 'channel':graph_wakeup.channel('coach').encode(), 'data':b'wake'}
        stream.get_message.side_effect = messages()
        with patch.dict(os.environ, FRONTEND_URL='https://example.invalid'), patch.object(
                graph_wakeup, '_client', return_value=redis):
            listener._listen()
        self.assertEqual(callback.call_count, 2)
        self.assertFalse(listener.connected.is_set())

    def test_silent_connection_and_failed_reconnect_do_not_generate_continuous_wakes(self):
        callback = Mock()
        listener = graph_wakeup.Listener(coach=callback)
        redis = MagicMock()
        stream = redis.__enter__.return_value.pubsub.return_value.__enter__.return_value
        stream.get_message.side_effect = [{'type': 'subscribe', 'data': 1}, None, None]
        def wait(delay):
            if delay == 2:
                listener.close()
        listener.closed.wait = Mock(side_effect=wait)
        with patch.dict(os.environ, FRONTEND_URL='https://example.invalid'), patch.object(
                graph_wakeup, '_client', side_effect=[redis, ConnectionError()]), patch.object(
                graph_wakeup, 'monotonic', side_effect=[0, 0, 900, 900, 931]):
            listener._listen()
        self.assertFalse(listener.connected.is_set())
        stream.ping.assert_called_once()
        self.assertEqual(callback.call_count, 2)  # initial catch-up and the original disconnect only
        self.assertEqual(listener.closed.wait.call_count, 2)

    def test_session_wake_preserves_separate_recording_review_deadline(self):
        from curriculum_api.management.commands import run_session_jobs as scheduler
        stop, wake = threading.Event(), threading.Event()
        with patch.object(scheduler, 'MIN_BATCH_GAP', 0), patch.object(
                scheduler, 'run_batch') as batch, patch.object(
                scheduler, 'call_command') as review, patch.object(scheduler, 'connections'):
            def process(limit):
                if batch.call_count == 1:
                    wake.set()
                else:
                    stop.set()
            batch.side_effect = process
            scheduler.serve(stop, wake, 10)
            self.assertEqual(batch.call_count, 2)
            review.assert_called_once_with('review_session_recordings')

    def test_inbox_outage_keeps_existing_jobs_without_enabling_broad_discovery(self):
        from curriculum_api.management.commands import process_session_results as worker
        from contextlib import nullcontext
        self.enterContext(patch.dict(os.environ, LMS_GRAPH_RECONCILE='true'))
        cursor = Mock()
        cursor.fetchone.return_value = None
        db = Mock()
        db.cursor.return_value = nullcontext(cursor)
        self.enterContext(patch.object(worker, 'connections', {'default':db}))
        self.enterContext(patch.object(worker.transaction, 'atomic', return_value=nullcontext()))
        self.enterContext(patch.object(worker, 'archive_runtime_preflight', return_value='isolated'))
        self.enterContext(patch('curriculum_api.lecture_events.service', side_effect=RuntimeError('synthetic')))
        for path in ('curriculum_api.tutor_video_jobs.reconcile_jobs',
                     'curriculum_api.tutor_video_jobs.resume_repaired_jobs',
                     'curriculum_api.tutor_video_jobs.resume_uploaded_publications',
                     'curriculum_api.recording_retry.run_pending',
                     'coach_api.recordings_bunny.run_pending',
                     'curriculum_api.bunny_module_collections.run_pending_collections',
                     'curriculum_api.meetings.infrastructure.live_recording_migration.run_pending_migrations',
                     'curriculum_api.session_captions.sync_pending_captions',
                     'curriculum_api.recording_health.publish_if_due',
                     'curriculum_api.montage_incidents.report_due'):
            self.enterContext(patch(path, return_value=0))
        self.enterContext(patch('curriculum_api.teams_people_refresh.sync_due_people',
                                return_value={'checked':0,'failed':0}))
        command = worker.Command()
        command.stdout = Mock()
        command.handle(scheduled=True, provision_container=False, limit=1)
        cursor.execute.assert_called_once()
        self.assertIn('FOR UPDATE SKIP LOCKED', cursor.execute.call_args.args[0])
        self.assertNotIn('INSERT INTO', cursor.execute.call_args.args[0])

    def test_log_summary_retains_only_allowlisted_counts(self):
        result = counters(['invalid', json.dumps({'event':'graph_call','graph_status':'http_403'}),
            json.dumps({'event':'graph_call','graph_status':'private@example.invalid'}),
            json.dumps({'event':'graph_calendar_comparison','row_count':12})])
        self.assertEqual(result, {'invalid_lines':1, 'calls':2, 'http_403':1, 'unknown':1, 'unchanged_versions':12})

    def test_replayed_notifications_do_not_inflate_accepted_delivery(self):
        lines = [json.dumps({'event': 'graph_notification', 'outcome': value})
                 for value in ('verified', 'duplicate', 'duplicate', 'rejected', 'untrusted', None, {})]
        self.assertEqual(counters(lines), {
            'verified': 1, 'duplicates': 2, 'rejections': 1, 'unknown_notifications': 3,
        })

    def test_call_dimensions_discard_identifiers_and_untrusted_operations(self):
        with delivery.job_scope('review-link', 'private'):
            self.assertEqual(delivery.call_dimensions('users/a/events/b?$select=id'),
                             {'operation_id': 'review-link', 'stage': 'events'})
        with delivery.job_scope('private', 'private'):
            self.assertEqual(delivery.call_dimensions('private?next=/events/'),
                             {'operation_id': 'other', 'stage': 'other'})


class CalendarMoveTests(TestCase):
    now = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    zone = ZoneInfo('Europe/London')
    link = 'https://teams.microsoft.com/meet/synthetic'

    def setUp(self):
        self.row = dict(id='row', scheduled_start='2027-02-01T10:00:00Z', scheduled_end='2027-02-01T11:00:00Z',
                        session_number=1, status='scheduled', graph_event_id='root')
        self.event = dict(id='root', type='singleInstance', onlineMeeting={'joinUrl':self.link},
                          isOrganizer=True, organizer={'emailAddress': {'address':'staff@example.invalid'}},
                          start={'dateTime':'2027-02-01T12:00:00Z'}, end={'dateTime':'2027-02-01T13:00:00Z'})
        self.series = dict(organizer_email='staff@example.invalid', graph_event_id='root', join_url=self.link)

    def test_future_single_move_reuses_original_event_and_replay_has_no_effect(self):
        observed = {}
        plan = cancellation_plan(self.series, [self.row], {}, Mock(return_value=self.event), observed=observed)
        self.assertFalse(plan['errors'])
        move = calendar_moves.move_for(self.row, observed['row'], self.link, self.now, self.zone)
        self.assertEqual(move['eventId'], 'root')
        self.assertEqual(move['exception']['durationMinutes'], 60)
        updated = dict(self.row, scheduled_start=move['start'], scheduled_end=move['end'])
        self.assertIsNone(calendar_moves.move_for(updated, self.event, self.link, self.now, self.zone))

    def test_history_and_unverified_link_cannot_move(self):
        with self.assertRaises(CalendarStateError):
            cancellation_plan(self.series, [self.row], {}, Mock(return_value=dict(self.event, isOrganizer=False)),
                              observed={})
        for field in ('actual_start', 'actual_end', 'participant_count', 'attendance_report_id'):
            self.assertIsNone(calendar_moves.move_for({**self.row, field:1}, self.event, self.link, self.now, self.zone))
        with self.assertRaises(CalendarStateError):
            calendar_moves.move_for(self.row, self.event, 'different', self.now, self.zone)

    def test_exception_before_first_snapshot_uses_original_time_and_parent(self):
        moved = dict(self.event, type='exception', id='new', seriesMasterId='root',
                     originalStart=self.row['scheduled_start'])
        master = dict(self.event, type='seriesMaster', exceptionOccurrences=[moved])
        observed = {}
        plan = cancellation_plan(self.series, [self.row], {}, Mock(side_effect=[master, {'value':[]}]), observed=observed)
        self.assertFalse(plan['errors'])
        self.assertEqual(observed['row']['id'], 'new')

    def test_move_checks_concurrent_saves_closures_and_conflicts_before_writing(self):
        from curriculum_api import views, teams_calendar_actions as actions
        module = {'session_overrides':{}, 'module_catalogue_id':'own'}
        plan = {'cancelledIds':[], 'snapshot':{}}
        args = self.series, [self.row], module, plan, {'row':self.event}
        self.enterContext(patch.object(calendar_moves, 'datetime', wraps=datetime)).now.return_value = self.now
        write = self.enterContext(patch.object(actions, 'persist_move'))
        current = self.enterContext(patch.object(actions, 'load_module', return_value={'modified':True}))
        self.enterContext(patch.object(views, 'module_cohort_selected_holidays', return_value=[]))
        closed = self.enterContext(patch.object(views, 'holiday_date_set', return_value={datetime(2027,2,1).date()}))
        self.enterContext(patch.object(views, 'module_stored_session_count', return_value=1))
        self.enterContext(patch.object(views, 'module_session_plan_for_count', return_value={'sessions':[]}))
        self.enterContext(patch.object(views, 'module_schedule_view', return_value={}))
        conflicts = self.enterContext(patch.object(views, 'find_tutor_schedule_conflicts', return_value=['busy']))
        with self.assertRaisesRegex(CalendarStateError, 'module changed'):
            calendar_moves.apply_verified_moves(*args)
        current.return_value = module
        with self.assertRaisesRegex(CalendarStateError, 'module plan'):
            calendar_moves.apply_verified_moves(*args)
        closed.return_value = set()
        with self.assertRaisesRegex(CalendarStateError, 'timetable conflict'):
            calendar_moves.apply_verified_moves(*args)
        write.assert_not_called()
        conflicts.return_value = []
        self.assertTrue(calendar_moves.apply_verified_moves(*args))
        write.assert_called_once()
        self.assertEqual(write.call_args.args[2]['session_overrides']['1']['date'], '2027-02-01')
        self.assertEqual(module['session_overrides'], {})

    def test_partial_or_ambiguous_exchange_translation_does_not_route(self):
        read = Mock(return_value={'value':[{'sourceId':'first', 'targetId':'immutable'}]})
        with self.assertRaises(ValueError):
            calendar_delivery._event_hashes(read, 'owner', ['first','missing'])
        result = calendar_delivery._event_hashes(read, 'owner', ['first'])
        self.assertEqual(len(result[0]), 64)
        self.assertNotIn('immutable', result)
