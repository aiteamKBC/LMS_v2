"""History remains owned while current plan writes preserve retired children."""
from . import training_plan_writes as service
from .test_training_plan_removal_reconciliation_no_db import RemovalBesideRetainedRowsTests
from django.test import SimpleTestCase


class ComponentRetirementTests(SimpleTestCase):
    write = RemovalBesideRetainedRowsTests.write

    def setUp(self):
        RemovalBesideRetainedRowsTests.setUp(self)
        service.LearnerTrainingPlanComponent.index[31].retired_at = '2026-12-26'
        self.snapshot = service.training_plan_snapshot(1, using='memory')

    def test_current_snapshot_omits_retired_component(self):
        current = self.snapshot.plan[0]['weeks'][0]['components']
        self.assertEqual([row['id'] for row in current], [30])
        self.assertEqual(service.LearnerTrainingPlanComponent.index[31].plan_week_id, 20)

    def test_profile_projection_keeps_history_rows_out_of_current_plan(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from .models import LearnerProfile
        active=SimpleNamespace(component_ref='A',component_title='Current',retired_at=None)
        retired=SimpleNamespace(component_ref='B',component_title='Previous',retired_at='2026-12-26')
        week=SimpleNamespace(week_ref='W',week_title='Week',components=Mock())
        week.components.all.return_value=[active,retired]
        module=SimpleNamespace(module_ref='M',module_title='Module',retired_at=None,weeks=Mock())
        module.weeks.all.return_value=[week]
        owner=SimpleNamespace(plan_modules=Mock());owner.plan_modules.all.return_value=[module]
        plan=LearnerProfile.training_plan.fget(owner)
        self.assertEqual(plan[0]['weeks'][0]['components'],[{'componentId':'A','componentTitle':'Current'}])
        self.assertEqual(week.components.all.return_value,[active,retired])

    def test_caseload_prefetch_loads_retirement_without_per_component_reads(self):
        from coach_api.caseload.infrastructure.profiles import caseload_plan_prefetches
        components=next(p for p in caseload_plan_prefetches() if p.prefetch_through.endswith('__components'))
        sql,_=components.queryset.query.get_compiler(using='enrolment').as_sql()
        self.assertIn('"learner_training_plan_components"."retired_at"',sql)

    def test_retained_history_prevents_parent_week_removal(self):
        plan = [{**self.snapshot.plan[0], 'weeks': [self.snapshot.plan[0]['weeks'][1]]}, self.snapshot.plan[1]]
        with self.assertRaises(service.TrainingPlanDependencyConflict):
            self.write(plan)
        self.assertIn(31, service.LearnerTrainingPlanComponent.index)

    def test_stale_plan_cannot_duplicate_retired_assignment(self):
        import copy
        plan = copy.deepcopy(list(self.snapshot.plan))
        plan[0]['weeks'][0]['components'].append({'componentId': 'keep-w1-c2'})
        with self.assertRaises(service.TrainingPlanDependencyConflict):
            self.write(plan)
        self.assertEqual(sum(r.curriculum_component_id == 'keep-w1-c2' for r in service.LearnerTrainingPlanComponent.rows), 1)
