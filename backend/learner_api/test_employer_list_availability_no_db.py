"""Employer list values survive a missing bulk projection without legacy reads."""
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from learner_api import canonical_learning, employer_portal
from old_otjh.service import ServiceError


class EmployerListAvailabilityTests(SimpleTestCase):
    @contextmanager
    def fixture(self, metrics=None, profiles=None):
        learner = SimpleNamespace(pk=101, email='learner@example.test', aptem_id='42')
        owner = {'id': 55, 'enrolment_id': 101, 'email': learner.email, 'aptem_id': 42,
                 'start_date': None, 'end_date': None, 'otjh_status': 'At risk'}
        with ExitStack() as stack:
            stack.enter_context(patch.object(canonical_learning, 'metrics_bulk', return_value=metrics or {}))
            lookup = stack.enter_context(patch.object(employer_portal.LearnerProfile.objects, 'filter'))
            lookup.return_value.values.return_value = [owner] if profiles is None else profiles
            fallback = stack.enter_context(patch.object(employer_portal, '_read_employer_home_progress',
                return_value={'otjh': {'actual': 12.5, 'planned': 100}}))
            plan = stack.enter_context(patch('learner_api.training_plan_dashboard.plan_planned_hours', return_value=80))
            stack.enter_context(patch('learner_api.dashboard_metrics.coach_otjh_target_to_date', return_value=20))
            yield learner, fallback, plan

    def attach(self, learner):
        cards = [{'id': str(learner.pk)}]
        employer_portal._attach_learner_otjh_progress(cards, [learner])
        return cards[0]

    def test_missing_bulk_row_uses_student_home_and_includes_saved_status(self):
        with self.fixture() as (learner, fallback, _plan):
            card = self.attach(learner)
        self.assertEqual(card['otjhProgress'], {'actual': 12.5, 'planned': 100, 'percent': 12.5, 'targetToDate': 20})
        self.assertEqual(card['otjhRisk'], 'at-risk')
        fallback.assert_called_once_with(learner)

    def test_zero_is_authoritative_and_does_not_trigger_fallback(self):
        with self.fixture({101: {'otjh': {'actual': 0, 'planned': 0}}}) as (learner, fallback, plan):
            card = self.attach(learner)
        self.assertEqual(card['otjhProgress']['actual'], 0)
        self.assertEqual(card['otjhProgress']['planned'], 0)
        self.assertIsNone(card['otjhProgress']['percent'])
        fallback.assert_not_called()
        plan.assert_not_called()

    def test_missing_plan_uses_existing_plan_reader_and_completed_hours(self):
        with self.fixture() as (learner, fallback, plan):
            fallback.return_value = {'otjh': {'actual': 90, 'completed_actual': 0, 'planned': None}}
            card = self.attach(learner)
        self.assertEqual(card['otjhProgress']['actual'], 0)
        self.assertEqual(card['otjhProgress']['planned'], 80)
        self.assertEqual(card['otjhProgress']['percent'], 0)
        plan.assert_called_once()

    def test_partial_bulk_values_are_filled_without_replacing_known_zero(self):
        for bulk, expected in (({'actual': 0, 'planned': None}, (0, 100, 0)),
                               ({'actual': None, 'planned': 50}, (12.5, 50, 25))):
            with self.subTest(bulk=bulk), self.fixture({101: {'otjh': bulk}}) as (learner, fallback, plan):
                progress = self.attach(learner)['otjhProgress']
                self.assertEqual((progress['actual'], progress['planned'], progress['percent']), expected)
                fallback.assert_called_once_with(learner)
                plan.assert_not_called()

    def test_absent_or_ambiguous_owner_cannot_supply_fallback_values(self):
        for profiles in ([], [{'enrolment_id': 101}, {'enrolment_id': 101}]):
            with self.subTest(profiles=profiles), self.fixture(profiles=profiles) as (learner, fallback, _plan):
                card = self.attach(learner)
                self.assertIsNone(card['otjhProgress'])
                self.assertEqual(card['otjhRisk'], 'unavailable')
                fallback.assert_not_called()

    def test_identity_mismatch_is_rejected_before_fallback(self):
        with self.fixture() as (learner, fallback, _plan):
            learner.email = 'different@example.test'
            with self.assertRaises(ServiceError):
                self.attach(learner)
            fallback.assert_not_called()

    def test_fallback_failure_preserves_available_saved_status(self):
        with self.fixture() as (learner, fallback, _plan):
            fallback.side_effect = RuntimeError('Synthetic read failure')
            with self.assertLogs(employer_portal.logger, level='ERROR'):
                card = self.attach(learner)
        self.assertIsNone(card['otjhProgress'])
        self.assertEqual(card['otjhRisk'], 'at-risk')

    def test_no_canonical_hours_remains_unavailable(self):
        with self.fixture() as (learner, fallback, _plan):
            fallback.return_value = None
            card = self.attach(learner)
        self.assertIsNone(card['otjhProgress'])

    def test_each_learner_receives_only_their_own_profile_values(self):
        with self.fixture() as (learner, fallback, _plan):
            other = SimpleNamespace(pk=102, email='other@example.test', aptem_id=None)
            cards = [{'id': '101'}, {'id': '102'}]
            employer_portal._attach_learner_otjh_progress(cards, [learner, other])
        self.assertEqual(cards[0]['otjhRisk'], 'at-risk')
        self.assertEqual(cards[1]['otjhRisk'], 'unavailable')
        self.assertIsNone(cards[1]['otjhProgress'])
        fallback.assert_called_once_with(learner)
