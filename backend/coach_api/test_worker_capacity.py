"""Capacity contract tests. No AWS, database, network or wall-clock sleeps."""
import os
import threading
import unittest
from unittest.mock import Mock, patch
from datetime import datetime

from . import worker_capacity as capacity, graph_wakeup


def ready():
    flag = threading.Event()
    flag.set()
    return flag


class DemandTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            'FRONTEND_URL': 'https://example.invalid',
            'LMS_COACH_WAKE_ARN': 'coach-wake', 'LMS_COACH_PARK_ARN': 'coach-park',
            'LMS_SESSION_WAKE_ARN': 'session-wake', 'LMS_SESSION_PARK_ARN': 'session-park',
        }))
        self.enterContext(patch.object(capacity, 'time', return_value=1800000000))
        self.clock = self.enterContext(patch.object(capacity, 'monotonic', return_value=100))
        self.start = self.enterContext(patch.object(capacity, '_start'))
        self.identity = self.enterContext(patch.object(capacity, '_identity', return_value='arn:task/test'))
        self.redis = self.enterContext(patch.object(graph_wakeup, '_publisher')).return_value
        self.redis.get.return_value = None
        self.pipe = self.redis.pipeline.return_value.__enter__.return_value
        self.barrier = capacity.IdleBarrier()
        self.clock.return_value = 162
        self.signal = threading.Event()
        self.connected = ready()

    def park(self, seconds=800):
        return self.barrier.park('session', seconds, self.signal, self.connected)

    def test_flags_off_no_capacity_calls_or_extra_cache_writes(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(self.park())
            capacity.publish(lambda: self.redis, ['jobs'], lambda key: key)
        self.pipe.publish.assert_called_once_with('jobs','wake')
        self.pipe.set.assert_not_called()
        self.pipe.get.assert_not_called()
        self.start.assert_not_called()

    def test_burst_one_wake_per_cold_service_no_mail_or_quality_capacity(self):
        topics = ['activity', 'coach', 'jobs', 'mail', 'quality', 'session']
        self.pipe.execute.return_value = [True, True, *([0]*6), None, None]
        graph_wakeup._publish(topics)
        self.assertEqual([c.args[0] for c in self.start.call_args_list], ['coach-wake','session-wake'])
        for call in self.start.call_args_list:
            self.assertEqual(call.args[2], {})
            self.assertEqual(call.args[1], 'wake-360000000')

    def test_healthy_listener_no_remote_request_until_it_drains(self):
        self.pipe.execute.return_value = [True, 1, None]
        graph_wakeup._publish(['session'])
        self.start.assert_not_called()
        self.pipe.execute.return_value = [True, 1, b'1']
        graph_wakeup._publish(['session'])
        self.start.assert_called_once_with('session-wake','wake-360000000',{})

    def test_disconnected_valkey_still_wakes_only_the_affected_service(self):
        self.pipe.execute.side_effect = ConnectionError()
        with self.assertLogs(graph_wakeup.__package__ + '.worker_capacity', 'WARNING'):
            graph_wakeup._publish(['jobs','quality'])
        self.start.assert_called_once_with('coach-wake','wake-360000000',{})

    def test_event_during_sleep_transition_vetoes_scale_in(self):
        self.redis.get.side_effect = [None, b'1']
        self.assertFalse(self.park())
        self.start.assert_not_called()
        self.assertFalse(self.barrier.draining)

    def test_active_work_short_deadline_and_disconnect_veto_scale_in(self):
        self.assertFalse(self.park(359))
        self.signal.set()
        self.assertFalse(self.park())
        self.signal.clear()
        self.connected.clear()
        self.assertFalse(self.park())
        self.connected.set()
        self.clock.return_value = 159
        self.assertFalse(self.park())
        self.identity.assert_not_called()
        self.start.assert_not_called()

    def test_all_five_lanes_must_wait_and_earliest_real_deadline_wins(self):
        def check():
            return self.barrier.park('coach', 900, self.signal, self.connected, lanes=5)
        lanes = [threading.Event() for _ in range(5)]
        for lane in lanes[:4]:
            self.enterContext(self.barrier.waiting(lane, 780))
        self.assertFalse(check())
        self.enterContext(self.barrier.waiting(lanes[4], 490))
        lanes[2].set()
        self.assertFalse(check())
        lanes[2].clear()
        self.assertTrue(check())
        self.assertFalse(check())
        self.start.assert_called_once()
        arn, name, body = self.start.call_args.args
        self.assertEqual((arn, name), ('coach-park','park-test'))
        self.assertEqual(datetime.fromisoformat(body['wakeAt']).timestamp(), 1800000370)
        self.assertEqual(datetime.fromisoformat(body['validUntil']).timestamp(), 1800000020)
        self.assertEqual(body['task'], 'arn:task/test')

    def test_lane_cannot_restart_after_an_accepted_drain(self):
        event = Mock()
        event.is_set.return_value = False
        event.wait.side_effect = lambda seconds: self.assertTrue(
            self.barrier.park('coach', 810, self.signal, self.connected, lanes=1))
        self.assertTrue(self.barrier.wait(event, 810))
        self.assertTrue(self.barrier.draining)

    def test_no_controller_request_on_missing_metadata_or_marker_failure(self):
        self.identity.side_effect = ValueError()
        with self.assertLogs(capacity.log, 'WARNING'):
            self.assertFalse(self.park())
        self.identity.side_effect = None
        self.clock.return_value += 61
        self.redis.set.return_value = False
        self.assertFalse(self.park())
        self.start.assert_not_called()

    def test_definitive_iam_refusal_keeps_worker_warm(self):
        error = ValueError()
        error.response = {'Error': {'Code':'AccessDeniedException'}}
        self.start.side_effect = error
        with self.assertLogs(capacity.log, 'ERROR'):
            self.assertFalse(self.park())
        self.assertFalse(self.barrier.draining)
        self.clock.return_value += 65
        self.assertFalse(self.park())
        self.start.assert_called_once()

    def test_ambiguous_timeout_freezes_new_claims_and_requests_wake(self):
        self.start.side_effect = [TimeoutError(), None]
        with self.assertLogs(capacity.log, 'ERROR'):
            self.assertTrue(self.park())
        self.assertTrue(self.barrier.draining)
        self.assertEqual([c.args[0] for c in self.start.call_args_list], ['session-park','session-wake'])

    def test_cold_starts_preserve_six_hour_discovery_and_retry_failures(self):
        register = Mock()
        self.redis.get.return_value = b'1800002400'
        self.assertEqual(capacity.scan_due('reviews', register, 21600), 2400)
        register.assert_not_called()
        self.redis.get.return_value = None
        register.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            capacity.scan_due('reviews', register, 21600)
        self.redis.set.assert_not_called()
        register.side_effect = None
        self.assertEqual(capacity.scan_due('reviews', register, 21600), 21600)
        self.redis.set.assert_called_once()

    def test_session_scheduler_only_drains_when_all_deadlines_allow(self):
        from curriculum_api.management.commands import run_session_jobs as jobs
        stop, signal = threading.Event(), threading.Event()
        def pause(seconds):
            self.clock.return_value += seconds
            return False
        signal.wait = Mock(side_effect=pause)
        stop.wait = Mock(side_effect=lambda seconds: stop.set())
        with patch.object(jobs, 'monotonic', self.clock), patch.object(jobs, 'connections'), patch.object(
                jobs, '_maintenance', return_value=800), patch.object(jobs, '_review', return_value=700):
            jobs.serve(stop, signal, 10, self.connected)
        self.assertEqual(self.start.call_args.args[0], 'session-park')
        self.assertEqual(datetime.fromisoformat(self.start.call_args.args[2]['wakeAt']).timestamp(), 1800000520)
        stop.wait.assert_called_once_with(65)
