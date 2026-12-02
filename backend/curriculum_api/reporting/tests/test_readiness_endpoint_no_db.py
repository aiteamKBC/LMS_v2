"""HTTP/read orchestration with synthetic ports; never accesses storage."""
import json
from contextlib import nullcontext
from unittest.mock import patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase

from curriculum_api.reporting.api import readiness
from curriculum_api.reporting.api import achievement_composition


class ReadinessEndpointTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get('/curriculum/programmes/P/learner-ksb-impact/?view=readiness&learnerStatus=all')
        modules = [{'module_catalogue_id': 'M', 'programme_id': 'P', 'group_id': 'G'}]
        weeks = [{'id': 'W', 'module_catalogue_id': 'M'}]
        components = [{'id': 'C', 'module_catalogue_id': 'M', 'week_id': 'W', 'expected_otjh': 2}]
        for name, value in {
            'curriculum_read_scope': nullcontext(),
            'scope_placement_lineage': {'found': True, 'programmeId': 'P'},
            'authoring_scope_data': (modules, weeks, components, []),
            'required_ksbs_for_request': [{'code': 'K1', 'source_type': 'standard', 'source_id': 'STD'}],
            'mappings_with_inferred_sources': [],
            'assigned_learners_for_scope': [{'id': 1, 'completedHours': 1}],
            'learner_plans_for_scope': {1: {'state': 'ready', 'otjh': 2, 'ksbWeights': {'K1': 20}}},
            'learner_progress_ksb_totals': {1: {'K1': 10}},
        }.items():
            setattr(self, name, self.enterContext(patch.object(readiness, name, return_value=value)))
        self.learners_with_accepted_hours = self.enterContext(
            patch.object(readiness, 'learners_with_accepted_hours', side_effect=lambda rows: rows))

    def test_readiness_route_bypasses_full_activity_builder_and_uses_strict_all_status_roster(self):
        with patch.object(achievement_composition, 'scope_learner_ksb_impact_payload', side_effect=AssertionError('Heavy activity read')):
            response = achievement_composition.curriculum_programme_learner_ksb_impact(self.request, 'P')
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body['otjhReadiness']['progressPercentage'], 50)
        self.assertEqual(body['ksbReadiness']['progressPercentage'], 50)
        self.assigned_learners_for_scope.assert_called_once_with('programme', 'P', '', lineage={'found': True, 'programmeId': 'P'}, strict=True)
        self.learner_progress_ksb_totals.assert_called_once_with([1], ['K1'], compact=True)

    def test_roster_failure_returns_503_without_inferred_zero(self):
        self.assigned_learners_for_scope.side_effect = DatabaseError('offline')
        response = readiness.programme_readiness_response(self.request, 'P')
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('otjhReadiness', json.loads(response.content))
        self.learner_progress_ksb_totals.assert_not_called()

    def test_missing_source_disables_only_ksb_measure(self):
        self.required_ksbs_for_request.return_value = []
        response = readiness.programme_readiness_response(self.request, 'P')
        body = json.loads(response.content)
        self.assertEqual(body['otjhReadiness']['state'], 'ready')
        self.assertEqual(body['ksbReadiness']['state'], 'unavailable')
        self.assertIsNone(body['ksbReadiness']['progressPercentage'])

    def test_completed_hours_come_from_canonical_accepted_hours(self):
        readiness.programme_readiness_response(self.request, 'P')
        self.learners_with_accepted_hours.assert_called_once_with([{'id': 1, 'completedHours': 1}])


class AcceptedHoursTests(SimpleTestCase):
    def test_snapshot_is_replaced_and_unavailable_identity_reads_as_missing(self):
        from curriculum_api.reporting.infrastructure.accepted_hours_runtime import learners_with_accepted_hours
        rows = [{'id': 1, 'enrolmentId': 11, 'completedHours': 0},
                {'id': 2, 'enrolmentId': 12, 'completedHours': 5},
                {'id': 3, 'enrolmentId': None, 'completedHours': 7}]
        facts = {11: {'completed_actual': 120.5, 'actual': 120.5}, 12: None}
        with patch('learner_api.canonical_learning.otjh_summary_bulk', return_value=facts) as bulk:
            result = learners_with_accepted_hours(rows)
        bulk.assert_called_once_with([11, 12])
        self.assertEqual([row['completedHours'] for row in result], [120.5, None, None])
