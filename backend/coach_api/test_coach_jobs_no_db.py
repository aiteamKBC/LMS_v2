"""run_coach_jobs command and the Activities snapshot retry/logging helpers."""

import os
from datetime import timedelta
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, override_settings

from coach_api import activity_plan_snapshots, recordings_jobs


class FakeThread:
    def __init__(self, name, alive=True):
        self.name, self._alive = name, alive

    def is_alive(self):
        return self._alive


class RetryAndLoggingTests(SimpleTestCase):
    def test_retry_backoff_grows_and_caps_at_an_hour(self):
        self.assertEqual(activity_plan_snapshots.retry_after(1), timedelta(minutes=1))
        self.assertEqual(activity_plan_snapshots.retry_after(3), timedelta(minutes=4))
        self.assertEqual(activity_plan_snapshots.retry_after(20), timedelta(minutes=60))

    def test_failure_summary_names_the_error_and_masks_emails(self):
        class ServiceError(Exception):
            def __init__(self, message, status=400, code=None):
                super().__init__(message)
                self.message, self.status, self.code = message, status, code

        line = activity_plan_snapshots.failure_summary(
            ServiceError('No plan for learner.person@example.org', status=404, code='missing'), 3)
        self.assertIn('ServiceError', line)
        self.assertIn('status=404', line)
        self.assertIn('code=missing', line)
        self.assertIn('failures=3', line)
        self.assertIn('<email>', line)
        self.assertNotIn('example.org', line)


@override_settings(COACH_ACTIVITY_PLAN_WORKER_ENABLED=True)
class RunCoachJobsTests(SimpleTestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {'COACH_RECORDINGS_AUTOMATIC': 'true'})
        env.start()
        self.addCleanup(env.stop)
        signals = mock.patch('coach_api.management.commands.run_coach_jobs.signal.signal')
        signals.start()
        self.addCleanup(signals.stop)

    def test_refuses_when_recordings_are_switched_off(self):
        os.environ['COACH_RECORDINGS_AUTOMATIC'] = 'false'
        with self.assertRaises(CommandError):
            call_command('run_coach_jobs')

    @override_settings(COACH_ACTIVITY_PLAN_WORKER_ENABLED=False)
    def test_refuses_when_snapshot_worker_is_switched_off(self):
        with self.assertRaises(CommandError):
            call_command('run_coach_jobs')

    def test_starts_both_workers_and_exits_when_a_thread_dies(self):
        threads = [FakeThread('coach-recordings-0'), FakeThread('coach-recordings-1', alive=False)]
        with mock.patch.object(recordings_jobs, 'start_workers', return_value=True) as start_recordings, \
                mock.patch.object(recordings_jobs, '_threads', threads), \
                mock.patch.object(activity_plan_snapshots, 'start_worker') as start_snapshots, \
                mock.patch.object(activity_plan_snapshots, '_thread', FakeThread('activity-plan-snapshots')), \
                mock.patch('coach_api.automatic_review_sessions.register_due_reviews') as register_sessions, \
                mock.patch('coach_api.outlook_review_links.register_lms_review_bookings'), \
                self.assertRaises(CommandError) as raised:
            call_command('run_coach_jobs', check_seconds=0.01)
        start_recordings.assert_called_once()
        start_snapshots.assert_called_once()
        register_sessions.assert_called_once()
        self.assertIn('coach-recordings-1', str(raised.exception))
        self.assertTrue(recordings_jobs._stop.is_set())
        recordings_jobs._stop.clear()

    def test_fails_fast_if_recording_workers_do_not_start(self):
        with mock.patch.object(recordings_jobs, 'start_workers', return_value=False), \
                mock.patch.object(activity_plan_snapshots, 'start_worker'):
            with self.assertRaises(CommandError):
                call_command('run_coach_jobs', check_seconds=0.01)

    def test_health_ticks_do_not_poll_the_review_inbox_before_its_deadline(self):
        from coach_api.management.commands import run_coach_jobs as runner

        # Three liveness checks over 90 seconds. A signal interrupts the wait
        # once, while the next durable inbox deadline is still 15 minutes away.
        elapsed = [0]
        stop, inbox = mock.Mock(), mock.Mock()
        stop.is_set.side_effect = lambda: elapsed[0] >= 90
        inbox.is_set.side_effect = lambda: elapsed[0] == 60
        inbox.wait.side_effect = lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)
        listener = mock.Mock()
        listener.connected.is_set.return_value = True
        with mock.patch.object(runner, 'threading', mock.Mock(Event=mock.Mock(side_effect=[stop, inbox]))), \
                mock.patch.object(runner, 'monotonic', side_effect=lambda: elapsed[0]), \
                mock.patch('coach_api.graph_wakeup.Listener', return_value=listener), \
                mock.patch('coach_api.graph_wakeup.enabled', return_value=True), \
                mock.patch('coach_api.worker_capacity.coach.park', return_value=False), \
                mock.patch('coach_api.graph_wakeup.idle_wait', side_effect=lambda delay: delay), \
                mock.patch('coach_api.review_events.tick', return_value=900) as tick, \
                mock.patch('coach_api.worker_capacity.scan_due', return_value=14400), \
                mock.patch.object(recordings_jobs, 'start_workers', return_value=True), \
                mock.patch.object(recordings_jobs, '_threads', [FakeThread('jobs')]), \
                mock.patch.object(recordings_jobs, '_stop'), \
                mock.patch.object(activity_plan_snapshots, 'start_worker'), \
                mock.patch.object(activity_plan_snapshots, '_thread', FakeThread('snapshots')):
            call_command('run_coach_jobs', check_seconds=30)
        self.assertEqual(inbox.wait.call_args_list, [mock.call(30)] * 3)
        self.assertEqual(tick.call_count, 2)
