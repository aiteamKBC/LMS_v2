"""Normalized Training Plan roster contracts; no database or network."""
from contextlib import ExitStack
from unittest.mock import patch

from django.test import SimpleTestCase

from . import attendance_assignments as roster
from curriculum_api.session_results import effective_module_register_rows


SOURCE_ROWS = [
    {'id': 101, 'username': 'Commercial Learner', 'email': 'c@example.test'},
    {'id': 102, 'username': 'Apprentice Learner', 'email': 'a@example.test'},
]
PLAN_ROWS = [(101, 'MOD-A'), (101, 'MOD-B'), (102, 'MOD-B')]


class NormalizedRosterFixture(SimpleTestCase):
    def managers(self, *, sources=SOURCE_ROWS, plans=PLAN_ROWS, profiles=None):
        stack = ExitStack()
        self.addCleanup(stack.close)
        source_manager = stack.enter_context(patch.object(roster.EnrolmentUser, 'all_learners'))
        source_query = source_manager.using.return_value
        source_query.values.return_value = list(sources)
        source_query.filter.return_value.values.return_value = list(sources)
        plan_manager = stack.enter_context(patch.object(roster.LearnerTrainingPlanModule, 'objects'))
        ordered = plan_manager.using.return_value.filter.return_value.values_list.return_value
        ordered.order_by.return_value = list(plans)
        profile_manager = stack.enter_context(patch.object(roster.LearnerProfile, 'objects'))
        profile_query = profile_manager.using.return_value.filter.return_value.values.return_value
        profile_query.distinct.return_value = list(profiles or [])
        return source_manager, plan_manager, profile_manager


class RosterSourcesTests(NormalizedRosterFixture):
    def test_normalized_memberships_build_the_compatibility_plan(self):
        sources, plans, _ = self.managers()
        result = roster.roster_sources()
        self.assertEqual(result[0].training_plan, [{'moduleId': 'MOD-A'}, {'moduleId': 'MOD-B'}])
        self.assertEqual(result[1].training_plan, [{'moduleId': 'MOD-B'}])
        plans.using.assert_called_once_with('enrolment')
        sources.using.assert_called_once_with('enrolment')

    def test_empty_normalized_plan_does_not_fall_back_to_legacy_json(self):
        self.managers(plans=[])
        result = roster.roster_sources()
        self.assertEqual([row.training_plan for row in result], [[], []])
        self.assertTrue(all(row.learning_plan == [] for row in result))

    def test_compatibility_row_shape_contains_no_placement_guess(self):
        self.managers()
        row = roster.roster_sources()[0]
        self.assertEqual(sorted(vars(row)),
                         ['email', 'learning_plan', 'pk', 'training_plan', 'username'])


class ModuleRosterTests(NormalizedRosterFixture):
    def test_roster_uses_only_profiles_with_the_normalized_module(self):
        profiles = [{'id': 1001, 'enrolment_id': 101, 'email': '', 'full_name': ''}]
        _, _, manager = self.managers(sources=[SOURCE_ROWS[0]], profiles=profiles)
        result = roster.module_roster('MOD-A')
        self.assertEqual(result, [{'learner_profile_id': 1001,
            'learner_email': 'c@example.test', 'learner_name': 'Commercial Learner'}])
        manager.using.return_value.filter.assert_called_once_with(
            plan_modules__curriculum_module_id='MOD-A', enrolment_id__isnull=False)

    def test_missing_profile_produces_no_roster(self):
        sources, _, _ = self.managers(profiles=[])
        self.assertEqual(roster.module_roster('MOD-A'), [])
        sources.using.assert_not_called()

    def test_profile_identity_is_retained_when_enrolment_display_fields_are_blank(self):
        profiles = [{'id': 1001, 'enrolment_id': 101,
                     'email': 'profile@example.test', 'full_name': 'Profile name'}]
        self.managers(sources=[{'id': 101, 'email': '', 'username': ''}], profiles=profiles)
        self.assertEqual(roster.module_roster('MOD-A')[0], {
            'learner_profile_id': 1001, 'learner_email': 'profile@example.test',
            'learner_name': 'Profile name'})

    def test_session_results_are_built_from_the_normalized_roster(self):
        profiles = [{'id': 1001, 'enrolment_id': 101, 'email': '', 'full_name': ''}]
        self.managers(sources=[SOURCE_ROWS[0]], profiles=profiles)
        with patch('curriculum_api.attendance.infrastructure.membership_reads.module_roster',
                   side_effect=roster.module_roster):
            rows = effective_module_register_rows('MOD-A', [
                {'id': 'PAST', 'attendance_report_id': 'R', 'actual_end': '2026-10-01'},
                {'id': 'FUTURE'},
            ])
        self.assertEqual({row['learner_profile_id'] for row in rows}, {1001})
        self.assertEqual([row['attendance_status'] for row in rows], ['absent', 'pending'])
        self.assertTrue(all(row['attended_seconds'] == 0 for row in rows))
