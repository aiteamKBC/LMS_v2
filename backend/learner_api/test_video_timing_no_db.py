"""Playback ownership regressions; in-memory I/O, no Django setup or database.

Run: python -m unittest backend.learner_api.test_video_timing_no_db -v
"""
import importlib.util
import sys
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import TestCase
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('video_timing_ownership', Path(__file__).with_name('timing_ownership.py'))
ownership = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ownership)


class VideoTimingTests(TestCase):
    def setUp(self):
        self.rows = {}
        self.at = datetime(2026, 12, 30, 10, tzinfo=timezone.utc)
        self.scope = dict(kind='commercial', learner_id='201', session_id='video', token_hash='synthetic')
        self.enterContext(patch.object(ownership, '_lock'))
        self.enterContext(patch.object(ownership, '_load', side_effect=self.load))
        self.enterContext(patch.object(ownership, '_save', side_effect=self.save))

    def load(self, cursor, owner, day, now, create=True):
        key = (owner, day)
        if key not in self.rows and not create:
            return None
        return deepcopy(self.rows.get(key, {'version': 1, 'sessions': {}}))

    def save(self, cursor, owner, day, state, now):
        self.rows[owner, day] = deepcopy(state)

    def prepare(self, seconds=0, **scope):
        ownership.reserve(None, **{**self.scope, **scope}, now=self.at + timedelta(seconds=seconds),
                          active=False, playback=True)

    def observe(self, intervals, seconds=27, playback=True, **scope):
        return ownership.observe(None, **{**self.scope, **scope}, started_at=self.at,
                                 now=self.at + timedelta(seconds=seconds), intervals=intervals, playback=playback)

    def seconds(self, intervals):
        return sum(b-a for a, b in intervals) // 1000

    def test_delayed_activation_preserves_all_27_seconds(self):
        self.prepare()
        ownership.reserve(None, **self.scope, now=self.at + timedelta(seconds=22), active=True, playback=True)
        self.assertEqual(self.seconds(self.observe([[0, 27000]])), 27)

    def test_pause_before_response_records_only_playback(self):
        self.prepare()
        self.assertEqual(self.seconds(self.observe([[0, 5000], [22000, 27000]])), 10)

    def test_preparing_or_pausing_does_not_grant_or_reserve_study_time(self):
        self.prepare()
        self.assertFalse(ownership.other_activity_active(None, kind='commercial', learner_id='201', now=self.at))
        self.assertEqual(self.observe([]), [])

    def test_retries_and_overlapping_video_sessions_cannot_double_count(self):
        self.prepare()
        self.prepare(session_id='second')
        self.observe([[0, 27000]])
        self.observe([[0, 27000]])
        self.assertEqual(self.observe([[0, 27000]], session_id='second'), [])
        grants = [session['grants'] for row in self.rows.values() for session in row['sessions'].values()]
        self.assertEqual(sum(self.seconds(value) for value in grants), 27)

    def test_existing_reading_grants_are_not_rewritten(self):
        ownership.reserve(None, **{**self.scope, 'session_id': 'reading'}, page=True, now=self.at)
        self.observe([[0, 5000]], session_id='reading', page=True, playback=False)
        self.prepare()
        self.assertEqual(self.seconds(self.observe([[0, 27000]])), 22)

    def test_prepared_windows_do_not_allow_offline_gaps(self):
        self.prepare()
        self.prepare(seconds=120)
        self.assertEqual(self.observe([[90000, 120000]], seconds=130), [])
        self.assertEqual(self.seconds(self.observe([[120000, 130000]], seconds=130)), 10)

    def test_unprepared_or_non_playback_activities_keep_the_old_gate(self):
        self.assertEqual(self.observe([[0, 27000]]), [])
        self.prepare()
        self.assertEqual(self.observe([[0, 27000]], playback=False), [])

    def test_identity_and_future_interval_validation_are_preserved(self):
        self.prepare()
        self.assertEqual(self.observe([[0, 27000]], learner_id='202'), [])
        with self.assertRaises(ownership.OwnershipError):
            self.observe([[0, 27000]], token_hash='different')
        with self.assertRaises(ownership.OwnershipError):
            self.observe([[0, 28000]])

    def test_playback_across_midnight_preserves_exact_seconds(self):
        self.at = self.at.replace(hour=23, minute=59, second=50)
        self.prepare()
        self.assertEqual(self.seconds(self.observe([[0, 27000]])), 27)

    def test_service_prepares_and_verifies_delayed_playback_without_a_database(self):
        # Load the real service with only its authentication decorator and
        # persistence boundary replaced. No runtime settings or .env is read.
        package = ModuleType('video_timing_fixture')
        package.__path__ = []
        service_spec = importlib.util.spec_from_file_location('video_timing_fixture.owned_timing',
            Path(__file__).with_name('owned_timing.py'))
        service = importlib.util.module_from_spec(service_spec)
        with patch.dict(sys.modules, {
            'video_timing_fixture': package,
            'video_timing_fixture.timing_ownership': ownership,
            'video_timing_fixture.timing_drafts': SimpleNamespace(token_hash=lambda token: token),
            'login.permissions': SimpleNamespace(learner_self_or_admin=lambda **kwargs: lambda view: view),
        }):
            service_spec.loader.exec_module(service)

        rows = self.rows
        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, sql, params):
                if not sql.startswith('SELECT session_id,windows'):
                    raise AssertionError('Unexpected SQL in isolated video fixture')
                self.prefix = params[0][:-1]
            def fetchall(self):
                return [(ownership._key(owner, day), deepcopy(state)) for (owner, day), state in rows.items()
                        if ownership._key(owner, day).startswith(self.prefix)]

        claims = dict(activityKind='video', countingMode='active_playback', activityId='MEDIA',
                      learnerKind='commercial', learnerId='201', sessionId='video', ownershipVersion=1)
        with patch.object(service, 'connections', {'enrolment': SimpleNamespace(cursor=Cursor)}), \
                patch.object(service, 'transaction', SimpleNamespace(atomic=lambda **kwargs: nullcontext())):
            prepared = service.start({'trackingToken': 'synthetic'}, claims, self.at)
            self.assertTrue(prepared['playbackPrepared'])
            result = service.record('synthetic', claims, self.at, intervals=[[0, 27000]], active=False,
                                    now=self.at + timedelta(seconds=27), producer='fixture')
            self.assertEqual(result['verifiedSeconds'], 27)
            self.assertEqual(service.evidence('synthetic', claims, self.at, self.at + timedelta(seconds=27))['ownedSeconds'], 27)
            self.assertFalse(service.start({'trackingToken': 'synthetic'},
                {**claims, 'activityKind': 'component', 'sessionId': 'audio'}, self.at).get('playbackPrepared', False))
