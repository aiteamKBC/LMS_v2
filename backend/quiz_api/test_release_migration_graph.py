"""Source graph contracts; no configured database connection is opened.

Run with the migration-only test settings used by the isolated graph runner.
All installed migrations must be enabled: hiding an app defeats these checks.
"""
import itertools
import unittest

from django.conf import settings
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.state import ProjectState


PREVIOUS_ENGAGEMENT = ('engagement_api', '0019_merge_feedback_branches')
ENGAGEMENT = ('engagement_api', '0020_merge_feedback_yes_no_link')
LEARNER = ('learner_api', '0040_merge_learner_branches')
LEARNER_JOIN = ('learner_api', '0046_component_chart_owner_lookup')
LEARNER_HEAD = ('learner_api', '0047_chart_index_recovery_boundary')
QUIZ = ('quiz_api', '0008_free_component_placements')


class ReleaseMigrationGraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if settings.MIGRATION_MODULES:
            raise AssertionError('The complete real migration graph must be enabled.')
        cls.loader = MigrationLoader(None)

    def test_complete_graph_has_no_conflicts_or_cycles(self):
        self.assertEqual(self.loader.detect_conflicts(), {})
        self.loader.graph.ensure_not_cyclic()

    def test_engagement_merge_preserves_both_leaves(self):
        self.assertEqual(self.loader.graph.leaf_nodes('engagement_api'), [ENGAGEMENT])
        merge = self.loader.disk_migrations[ENGAGEMENT]
        self.assertEqual(set(merge.dependencies), {
            ('engagement_api', '0019_feedback_yes_no_link'),
            PREVIOUS_ENGAGEMENT,
        })
        self.assertEqual(merge.operations, [])
        previous = self.loader.disk_migrations[PREVIOUS_ENGAGEMENT]
        self.assertEqual(set(previous.dependencies), {
            ('engagement_api', '0016_merge_engagement_outbox'),
            ('engagement_api', '0018_attendee_email_settings'),
        })
        self.assertEqual(previous.operations, [])

    def test_learner_merge_preserves_all_three_leaves(self):
        self.assertIn(LEARNER, self.loader.graph.forwards_plan(LEARNER_HEAD))
        merge = self.loader.disk_migrations[LEARNER]
        self.assertEqual(set(merge.dependencies), {
            ('learner_api', '0028_attendance_mode_history'),
            ('learner_api', '0033_canonical_free_course_ledger_identity'),
            ('learner_api', '0039_progress_update_revisions'),
        })
        self.assertEqual(merge.operations, [])

    def test_current_learner_head_preserves_both_branches_and_recovery_boundary(self):
        self.assertEqual(self.loader.graph.leaf_nodes('learner_api'), [LEARNER_HEAD])
        join = self.loader.disk_migrations[LEARNER_JOIN]
        self.assertEqual(set(join.dependencies), {
            ('learner_api', '0041_coach_chart_input_cache'),
            ('learner_api', '0045_free_course_credit_reporting'),
        })
        boundary = self.loader.disk_migrations[LEARNER_HEAD]
        self.assertEqual(boundary.dependencies, [LEARNER_JOIN])
        self.assertEqual(len(boundary.operations), 1)
        self.assertFalse(boundary.operations[0].reversible)
        self.assert_parent_orders_commute(LEARNER_JOIN)

    def test_coach_and_audit_migration_state_matches_current_models(self):
        from django.apps import apps
        from django.db.migrations.autodetector import MigrationAutodetector
        from django.db.migrations.questioner import NonInteractiveMigrationQuestioner
        delta = MigrationAutodetector(
            self.loader.project_state(), ProjectState.from_apps(apps),
            NonInteractiveMigrationQuestioner(specified_apps={'coach_api', 'audit_api'}),
        ).changes(graph=self.loader.graph, trim_to_apps={'coach_api', 'audit_api'})
        self.assertEqual(delta, {})

    def assert_parent_orders_commute(self, target):
        parents = self.loader.disk_migrations[target].dependencies
        expected = self.loader.project_state(nodes=[target])
        for order in itertools.permutations(parents):
            with self.subTest(order=order):
                state, applied = ProjectState(), set()
                for parent in order:
                    for key in self.loader.graph.forwards_plan(parent):
                        if key not in applied:
                            state = self.loader.disk_migrations[key].mutate_state(state)
                            applied.add(key)
                state = self.loader.disk_migrations[target].mutate_state(state)
                self.assertEqual(state.models, expected.models)
                self.assertEqual(len(applied), len(set(applied)))

    def test_engagement_both_parent_orders_have_identical_state(self):
        self.assert_parent_orders_commute(ENGAGEMENT)
        self.assert_parent_orders_commute(PREVIOUS_ENGAGEMENT)

    def test_learner_all_six_parent_orders_have_identical_state(self):
        self.assert_parent_orders_commute(LEARNER)

    def test_quiz_target_does_not_pull_in_unrelated_branch_heads(self):
        ancestors = self.loader.graph.forwards_plan(QUIZ)
        self.assertNotIn(ENGAGEMENT, ancestors)
        self.assertNotIn(PREVIOUS_ENGAGEMENT, ancestors)
        self.assertNotIn(('engagement_api', '0019_feedback_yes_no_link'), ancestors)
        self.assertNotIn(LEARNER, ancestors)
        self.assertIn(('curriculum_api', '0084_free_course_authoring_prerequisites'), ancestors)
        self.assertIn(('learner_api', '0025_legacy_quiz_retake_grants'), ancestors)
        # 0084 and 0007 are independent parents. The release runbook applies
        # 0084 explicitly first; an unqualified plan need not order them so.
        self.assertLess(ancestors.index(('curriculum_api', '0084_free_course_authoring_prerequisites')),
                        ancestors.index(QUIZ))
        self.assertLess(ancestors.index(('quiz_api', '0007_remove_quiz_defaults')), ancestors.index(QUIZ))

    def test_merge_changes_neither_historical_quiz_state_nor_ownership_fields(self):
        state = self.loader.project_state()
        quiz = state.models[('quiz_api', 'quizpackage')]
        self.assertIn('programme_id', quiz.fields)
        self.assertIn('week_id', quiz.fields)
        self.assertEqual(quiz.options['db_table'], '"curriculum"."quizzes"')

    def test_shared_ancestors_are_scheduled_once(self):
        for target in (ENGAGEMENT, LEARNER, LEARNER_JOIN, LEARNER_HEAD):
            plan = self.loader.graph.forwards_plan(target)
            self.assertEqual(len(plan), len(set(plan)))
            for parent in self.loader.disk_migrations[target].dependencies:
                self.assertLess(plan.index(parent), plan.index(target))
