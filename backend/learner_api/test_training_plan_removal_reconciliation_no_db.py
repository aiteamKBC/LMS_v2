"""Removals beside retained rows, on the Python row store of the reconciliation tests.

The shared harness forbids deletes; here removed rows are dropped so the
retained-row filters run with non-empty removal sets.
"""
from contextlib import nullcontext
from unittest.mock import patch

from django.test import SimpleTestCase

from . import training_plan_writes as service
from .test_training_plan_reconciliation_no_db import Query, model, setrows


def _delete(query):
    ids = {row.id for row in query.rows}
    query.model.rows = [row for row in query.model.rows if row.id not in ids]
    for row_id in ids:
        query.model.index.pop(row_id, None)
    return len(ids), {}


class RemovalBesideRetainedRowsTests(SimpleTestCase):
    def setUp(self):
        names = ['ModuleAuthoringModule', 'ModuleAuthoringWeek', 'ModuleAuthoringComponent',
                 'LearnerProfile', 'LearnerProgressEntry', 'LearnerTrainingPlanModule',
                 'LearnerTrainingPlanWeek', 'LearnerTrainingPlanComponent']
        self.enterContext(patch.multiple(service, **{name: model(name) for name in names}))
        self.enterContext(patch.object(service.transaction, 'atomic', side_effect=lambda **kw: nullcontext()))
        self.enterContext(patch.object(Query, 'delete', _delete))
        setrows(service.LearnerProfile, [{'id': 1}])
        setrows(service.ModuleAuthoringModule, [{'id': 'keep'}, {'id': 'drop'}])
        setrows(service.ModuleAuthoringWeek, [
            {'id': 'keep-w1', 'module_catalogue_id': 'keep'},
            {'id': 'keep-w2', 'module_catalogue_id': 'keep'},
            {'id': 'drop-w', 'module_catalogue_id': 'drop'}])
        setrows(service.ModuleAuthoringComponent, [
            {'id': f'{week}-c{i}', 'week_id': week, 'module_catalogue_id': week.split('-')[0], 'status': 'active'}
            for week in ('keep-w1', 'keep-w2', 'drop-w') for i in (1, 2)])
        setrows(service.LearnerTrainingPlanModule, [
            {'id': 10, 'learner_id': 1, 'curriculum_module_id': 'keep', 'position': 1},
            {'id': 11, 'learner_id': 1, 'curriculum_module_id': 'drop', 'position': 2}])
        setrows(service.LearnerTrainingPlanWeek, [
            {'id': 20, 'plan_module_id': 10, 'curriculum_week_id': 'keep-w1', 'position': 1},
            {'id': 21, 'plan_module_id': 10, 'curriculum_week_id': 'keep-w2', 'position': 2},
            {'id': 22, 'plan_module_id': 11, 'curriculum_week_id': 'drop-w', 'position': 1}])
        setrows(service.LearnerTrainingPlanComponent, [
            {'id': 30, 'plan_week_id': 20, 'curriculum_component_id': 'keep-w1-c1', 'position': 1},
            {'id': 31, 'plan_week_id': 20, 'curriculum_component_id': 'keep-w1-c2', 'position': 2},
            {'id': 32, 'plan_week_id': 21, 'curriculum_component_id': 'keep-w2-c1', 'position': 1},
            {'id': 33, 'plan_week_id': 21, 'curriculum_component_id': 'keep-w2-c2', 'position': 2},
            {'id': 34, 'plan_week_id': 22, 'curriculum_component_id': 'drop-w-c1', 'position': 1},
            {'id': 35, 'plan_week_id': 22, 'curriculum_component_id': 'drop-w-c2', 'position': 2}])
        setrows(service.LearnerProgressEntry, [])
        self.snapshot = service.training_plan_snapshot(1, using='memory')

    def write(self, plan):
        return service.reconcile_training_plan(
            1, plan, using='memory', reorder=False, expected_version=self.snapshot.plan_version,
            authorization=service.TrainingPlanAuthorization.for_staff())

    def test_dropping_a_module_and_a_week_keeps_retained_ids_and_positions(self):
        keep = self.snapshot.plan[0]
        requested = [{**keep, 'weeks': [keep['weeks'][0]]}]
        result = self.write(requested)

        self.assertEqual(len(result.plan), 1)
        module = result.plan[0]
        self.assertEqual((module['id'], module['moduleId'], module['position']), (10, 'keep', 1))
        self.assertEqual([week['id'] for week in module['weeks']], [20])
        self.assertEqual([(c['id'], c['position']) for c in module['weeks'][0]['components']], [(30, 1), (31, 2)])
        self.assertEqual(sorted(row.id for row in service.LearnerTrainingPlanWeek.rows), [20])
        self.assertEqual(sorted(row.id for row in service.LearnerTrainingPlanComponent.rows), [30, 31])
        self.assertEqual(result.changes['modules']['deleted'], 1)
        self.assertEqual(result.changes['weeks']['deleted'], 2)
        self.assertEqual(result.changes['components']['deleted'], 4)
        self.assertEqual(service.training_plan_snapshot(1, using='memory').plan_version, result.plan_version)
