"""Assignment decisions with storage mocked; every real DB connection is denied."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from curriculum_api import module_plan_rows
from learner_api.training_plan_writes import TrainingPlanConflict, TrainingPlanDependencyConflict


class CanonicalAssignmentTests(SimpleTestCase):
    def setUp(self):
        self.source = SimpleNamespace(pk=101)
        self.enterContext(patch.object(module_plan_rows, 'profile_for', return_value=SimpleNamespace(pk=7)))
        self.snapshot = self.enterContext(patch.object(module_plan_rows, 'training_plan_snapshot'))
        self.expand = self.enterContext(patch.object(module_plan_rows.plans, '_canonical_tree_for_modules'))
        self.expand.side_effect = lambda ids: [{'moduleId': value, 'weeks': []} for value in ids]
        self.reconcile = self.enterContext(patch.object(module_plan_rows, 'reconcile_training_plan'))
        self.reconcile.return_value = SimpleNamespace(changed=True)
        self.commit = self.enterContext(patch.object(module_plan_rows.transaction, 'on_commit'))

    def plan(self, modules):
        self.snapshot.return_value = SimpleNamespace(plan=modules, plan_version='version-before')

    def test_adding_module_preserves_existing_retired_children_and_ignores_inheritance(self):
        historical = {'moduleId': 'M-OLD', 'weeks': [{'weekId': 'W-OLD', 'components': [{'componentId': 'C-OLD'}]}]}
        self.plan([historical])
        module_plan_rows.save_assignment(self.source, add_ids=['M-NEW'], inherited_ids=['M-SIBLING'])
        desired = self.reconcile.call_args.args[1]
        self.assertEqual(desired, [historical, {'moduleId': 'M-NEW', 'weeks': []}])
        self.assertEqual(self.reconcile.call_args.kwargs['expected_version'], 'version-before')
        self.expand.assert_called_once_with(['M-NEW'])

    def test_first_explicit_assignment_keeps_other_inherited_modules(self):
        self.plan([])
        module_plan_rows.save_assignment(self.source, add_ids=['M-NEW'], inherited_ids=['M-INHERITED'])
        self.assertEqual([row['moduleId'] for row in self.reconcile.call_args.args[1]], ['M-INHERITED', 'M-NEW'])

    def test_remove_one_inherited_module_materializes_the_remaining_selection(self):
        self.plan([])
        module_plan_rows.save_assignment(self.source, remove_ids=['M-REMOVE'], inherited_ids=['M-REMOVE', 'M-KEEP'])
        self.assertEqual(self.reconcile.call_args.args[1], [{'moduleId': 'M-KEEP', 'weeks': []}])

    def test_removing_final_module_has_explicit_conflict_without_deletion(self):
        for current, inherited in (([{'moduleId': 'M-LAST', 'weeks': []}], []), ([], ['M-LAST'])):
            with self.subTest(current=current):
                self.plan(current)
                with self.assertRaises(TrainingPlanConflict) as raised:
                    module_plan_rows.save_assignment(self.source, remove_ids=['M-LAST'], inherited_ids=inherited)
                self.assertEqual(raised.exception.code, 'empty_training_plan_not_allowed')
        self.reconcile.assert_not_called()

    def test_historical_progress_conflict_is_not_hidden_or_followed_by_cache_success(self):
        self.plan([{'moduleId': 'M-REMOVE', 'weeks': []}, {'moduleId': 'M-KEEP', 'weeks': []}])
        self.reconcile.side_effect = TrainingPlanDependencyConflict('historical_progress_dependency', 'Historical progress exists.')
        with self.assertRaises(TrainingPlanDependencyConflict):
            module_plan_rows.save_assignment(self.source, remove_ids=['M-REMOVE'])
        self.commit.assert_not_called()
