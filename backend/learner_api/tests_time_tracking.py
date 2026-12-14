from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils.dateparse import parse_datetime

from .time_tracking import (
    TrackingSessionError,
    component_access_is_open,
    issue_tracking_session as _issue_tracking_session,
    outside_uk_working_hours,
    verify_tracking_session,
)


def issue_tracking_session(**kwargs):
    # Signature/rule unit tests use the approved client protocol. The isolated
    # PostgreSQL suite verifies the persistent ownership boundary itself.
    with patch('learner_api.owned_timing.start', return_value={}):
        return _issue_tracking_session(**kwargs, ownership=True)


class TimeTrackingSessionTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('learner_api.owned_timing.evidence', return_value={'ownedSeconds': 20}))
        holiday_patch = patch('learner_api.time_tracking.is_working_hours_holiday', return_value=False)
        self.holidays = holiday_patch.start()
        self.addCleanup(holiday_patch.stop)
        self.session = issue_tracking_session(
            activity_kind="video",
            activity_id="COMP-1",
            learner_kind="apprenticeship",
            learner_id="230",
            counting_mode="active_playback",
            issued_at=datetime(2026, 7, 15, 12, 0, tzinfo=ZoneInfo("UTC")),
        )
        self.started_at = parse_datetime(self.session["startedAt"])

    def verify(self, **overrides):
        values = {
            "activity_kind": "video",
            "activity_id": "COMP-1",
            "learner_kind": "apprenticeship",
            "learner_id": "230",
            "claimed_seconds": 12,
            "submitted_at": self.started_at + timedelta(seconds=20),
        }
        values.update(overrides)
        return verify_tracking_session(self.session["trackingToken"], **values)

    def test_verified_time_is_active_counter_when_within_server_session(self):
        result = self.verify()
        self.assertEqual(result["claimedSeconds"], 12)
        self.assertEqual(result["serverSessionSeconds"], 20)
        self.assertEqual(result["verifiedSeconds"], 12)
        self.assertEqual(result["source"], "signed_session_owned_active_playback")

    def test_claim_cannot_exceed_signed_server_session(self):
        result = self.verify(claimed_seconds=999)
        self.assertEqual(result["verifiedSeconds"], 20)

    def test_token_cannot_be_reused_for_another_learner_or_activity(self):
        with self.assertRaisesRegex(TrackingSessionError, "does not match"):
            self.verify(learner_id="231")
        with self.assertRaisesRegex(TrackingSessionError, "does not match"):
            self.verify(activity_id="COMP-2")

    def test_tampered_token_is_rejected(self):
        tampered = self.session["trackingToken"] + "x"
        with self.assertRaisesRegex(TrackingSessionError, "invalid"):
            verify_tracking_session(
                tampered,
                activity_kind="video",
                activity_id="COMP-1",
                learner_kind="apprenticeship",
                learner_id="230",
                claimed_seconds=10,
            )

    def test_negative_or_non_numeric_claim_is_rejected(self):
        for value in (-1, "not-a-number"):
            with self.subTest(value=value), self.assertRaisesRegex(TrackingSessionError, "non-negative"):
                self.verify(claimed_seconds=value)

    def test_rejection_codes_distinguish_expired_invalid_and_wrong_owner(self):
        from django.core import signing
        for failure, code in [(signing.SignatureExpired('synthetic'), 'expired_tracking_session'),
                              (signing.BadSignature('synthetic'), 'invalid_tracking_signature')]:
            with self.subTest(code=code), patch('learner_api.time_tracking.signing.loads', side_effect=failure):
                with self.assertRaises(TrackingSessionError) as raised:
                    self.verify()
                self.assertEqual(raised.exception.code, code)
        with self.assertRaises(TrackingSessionError) as raised:
            self.verify(learner_id='another-owner')
        self.assertEqual(raised.exception.code, 'tracking_identity_mismatch')

    def test_expiry_is_still_enforced_by_real_signed_token_validation(self):
        with patch('django.core.signing.time.time', return_value=100):
            session = issue_tracking_session(activity_kind='video', activity_id='COMP-1',
                learner_kind='apprenticeship', learner_id='230', counting_mode='active_playback',
                issued_at=self.started_at)
        # Expired legacy signatures may only resume when a durable checkpoint
        # exists. This unit test has no database; the storage suite tests both
        # real missing and recovered rows.
        with patch('django.core.signing.time.time', return_value=100 + 86401), \
                patch('learner_api.timing_drafts.ActivityTimingDraft.objects') as drafts:
            drafts.using.return_value.filter.return_value.first.return_value = None
            with self.assertRaises(TrackingSessionError) as raised:
                verify_tracking_session(session['trackingToken'], activity_kind='video', activity_id='COMP-1',
                    learner_kind='apprenticeship', learner_id='230', claimed_seconds=12,
                    submitted_at=self.started_at + timedelta(seconds=20))
        self.assertEqual(raised.exception.code, 'expired_tracking_session')

    def test_reward_observation_expiry_keeps_its_recoverable_reason(self):
        import inspect
        import json
        from types import SimpleNamespace
        from . import reward_tracking, mobile
        request = SimpleNamespace(body=json.dumps({'trackingToken': 'expired', 'activityKind': 'video', 'activityId': 'COMP-1'}).encode(),
                                  mobile_context=(None, SimpleNamespace(pk=230), 'apprenticeship', SimpleNamespace(pk=23)))
        with patch.object(reward_tracking, 'resolve', return_value={}), patch.object(reward_tracking, 'verify_tracking_session',
                side_effect=TrackingSessionError('The activity timing session has expired.', code='expired_tracking_session')):
            with self.assertRaises(mobile.MobileError) as raised:
                inspect.unwrap(reward_tracking.observations)(request)
        self.assertEqual(raised.exception.code, 'expired_tracking_session')

    def test_counting_mode_must_match_activity_kind(self):
        with self.assertRaisesRegex(TrackingSessionError, "not valid"):
            issue_tracking_session(
                activity_kind="quiz",
                activity_id="7",
                learner_kind="apprenticeship",
                learner_id="230",
                counting_mode="visible_page",
                issued_at=datetime(2026, 7, 15, 12, 0, tzinfo=ZoneInfo("UTC")),
            )

    def test_audio_component_can_verify_active_playback_with_the_same_session_cap(self):
        session = issue_tracking_session(
            activity_kind="component", activity_id="AUDIO-1",
            learner_kind="commercial", learner_id="321",
            counting_mode="active_playback", issued_at=self.started_at,
        )
        result = verify_tracking_session(
            session["trackingToken"], activity_kind="component", activity_id="AUDIO-1",
            learner_kind="commercial", learner_id="321", claimed_seconds=999,
            submitted_at=self.started_at + timedelta(seconds=20),
        )
        self.assertEqual(result["verifiedSeconds"], 20)
        self.assertEqual(result["source"], "signed_session_owned_active_playback")
        with self.assertRaisesRegex(TrackingSessionError, "does not match"):
            verify_tracking_session(
                session["trackingToken"], activity_kind="component", activity_id="AUDIO-2",
                learner_kind="commercial", learner_id="321", claimed_seconds=20,
                submitted_at=self.started_at + timedelta(seconds=20),
            )

    def test_component_access_is_open_before_during_and_after_old_hours(self):
        self.assertTrue(component_access_is_open(datetime(2026, 1, 15, 6, 59, tzinfo=ZoneInfo("UTC"))))
        self.assertTrue(component_access_is_open(datetime(2026, 1, 15, 7, 0, tzinfo=ZoneInfo("UTC"))))
        self.assertTrue(component_access_is_open(datetime(2026, 1, 15, 18, 59, tzinfo=ZoneInfo("UTC"))))
        self.assertTrue(component_access_is_open(datetime(2026, 1, 15, 19, 0, tzinfo=ZoneInfo("UTC"))))

    def test_component_access_is_open_all_weekend(self):
        self.assertTrue(component_access_is_open(datetime(2026, 1, 17, 10, 0, tzinfo=ZoneInfo("UTC"))))
        self.assertTrue(component_access_is_open(datetime(2026, 7, 19, 10, 0, tzinfo=ZoneInfo("UTC"))))

    def test_outside_working_hours_uses_uk_weekdays_and_gmt_boundaries(self):
        self.assertTrue(outside_uk_working_hours(datetime(2026, 1, 15, 7, 59, tzinfo=ZoneInfo("UTC"))))
        self.assertFalse(outside_uk_working_hours(datetime(2026, 1, 15, 8, 0, tzinfo=ZoneInfo("UTC"))))
        self.assertFalse(outside_uk_working_hours(datetime(2026, 1, 15, 16, 59, tzinfo=ZoneInfo("UTC"))))
        self.assertTrue(outside_uk_working_hours(datetime(2026, 1, 15, 17, 0, tzinfo=ZoneInfo("UTC"))))

    def test_outside_working_hours_applies_bst_and_weekends(self):
        self.assertTrue(outside_uk_working_hours(datetime(2026, 7, 15, 6, 59, tzinfo=ZoneInfo("UTC"))))
        self.assertFalse(outside_uk_working_hours(datetime(2026, 7, 15, 7, 0, tzinfo=ZoneInfo("UTC"))))
        self.assertFalse(outside_uk_working_hours(datetime(2026, 7, 15, 15, 59, tzinfo=ZoneInfo("UTC"))))
        self.assertTrue(outside_uk_working_hours(datetime(2026, 7, 15, 16, 0, tzinfo=ZoneInfo("UTC"))))
        self.assertTrue(outside_uk_working_hours(datetime(2026, 7, 18, 12, 0, tzinfo=ZoneInfo("UTC"))))

    def test_weekday_holiday_requires_declaration_during_working_hours(self):
        self.holidays.return_value = True
        self.assertTrue(outside_uk_working_hours(datetime(2026, 12, 25, 12, tzinfo=ZoneInfo('UTC'))))
        self.holidays.assert_called_with(
            datetime(2026, 12, 25).date(), component_id=None, quiz_id=None,
        )

    def test_time_tracking_passes_activity_scope_to_the_canonical_holiday_rule(self):
        self.holidays.return_value = True
        self.assertTrue(outside_uk_working_hours(
            datetime(2026, 12, 25, 12, tzinfo=ZoneInfo('UTC')),
            component_id='COMP-1',
        ))
        self.holidays.assert_called_with(
            datetime(2026, 12, 25).date(), component_id='COMP-1', quiz_id=None,
        )

    def test_tracking_can_start_and_submit_outside_the_old_window(self):
        started_at = datetime(2026, 1, 18, 22, 0, tzinfo=ZoneInfo("UTC"))
        session = issue_tracking_session(
            activity_kind="video",
            activity_id="COMP-1",
            learner_kind="apprenticeship",
            learner_id="230",
            counting_mode="active_playback",
            issued_at=started_at,
        )
        result = verify_tracking_session(
            session["trackingToken"],
            activity_kind="video",
            activity_id="COMP-1",
            learner_kind="apprenticeship",
            learner_id="230",
            claimed_seconds=10,
            submitted_at=started_at + timedelta(seconds=20),
        )
        self.assertEqual(result["verifiedSeconds"], 10)
