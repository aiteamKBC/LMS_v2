"""Canonical service and adapter regression tests with Python row stores only.

Deletes fail loudly; these tests do not model SQL locks, transactions or triggers.
"""
import copy
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from . import training_plan_writes as service, learning_plan

class Query:

    def __init__(self, model, rows=None):
        self.model = model
        self.rows = model.rows if rows is None else rows

    def using(self, alias):
        assert alias == 'memory'
        return self

    def select_for_update(self):
        return self

    def only(self, *fields):
        return self

    def filter(self, **kw):

        def match(r):
            for key, val in kw.items():
                field = key.removesuffix('__in').removesuffix('__isnull')
                field = 'id' if field == 'pk' else field
                if key.endswith('__in'):
                    if getattr(r, field) not in val:
                        return False
                elif key.endswith('__isnull'):
                    if (getattr(r, field) is None) != val:
                        return False
                elif getattr(r, field) != val:
                    return False
            return True
        return Query(self.model, [r for r in self.rows if match(r)])

    def order_by(self, *fields):
        return Query(self.model, sorted(self.rows, key=lambda r: tuple((getattr(r, f) for f in fields)))) if fields else self

    def first(self):
        return next(iter(self.rows), None)

    def in_bulk(self, ids):
        return {i: self.model.index[i] for i in ids if i in self.model.index}

    def values(self, *fields):
        return QueryValues([{f: getattr(r, f) for f in fields} for r in self.rows])

    def values_list(self, *fields, flat=False):
        if flat:
            assert len(fields) == 1
            return [getattr(r, fields[0]) for r in self.rows]
        return [tuple((getattr(r, f) for f in fields)) for r in self.rows]

    def bulk_update(self, rows, fields):
        return len(rows)

    def bulk_create(self, rows, batch_size=None):
        assert batch_size and batch_size > 0
        self.model.bulk_calls.append((len(rows), batch_size))
        for row in rows:
            row._insert()
        return rows

    def delete(self):
        raise AssertionError('Any delete is forbidden in this additive rehearsal')

    def __iter__(self):
        return iter(self.rows)

class QueryValues(list):

    def order_by(self, *args):
        return self

class Manager:

    def __init__(self, model):
        self.model = model

    def using(self, alias):
        return Query(self.model).using(alias)

class Model:

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def save(self, using, force_insert):
        assert using == 'memory' and force_insert
        type(self).save_calls += 1
        self._insert()

    def _insert(self):
        cls = type(self)
        self.id = cls.nextid
        cls.nextid += 1
        cls.rows.append(self)
        cls.index[self.id] = self

def model(name):
    cls = type(name, (Model,), {})
    if name in ('LearnerTrainingPlanModule', 'LearnerTrainingPlanComponent'):
        cls.retired_at = None
    cls.rows = []
    cls.index = {}
    cls.nextid = 1
    cls.save_calls = 0
    cls.bulk_calls = []
    cls._base_manager = cls.objects = Manager(cls)
    return cls

def setrows(cls, rows):
    cls.rows = [cls(**copy.deepcopy(r)) for r in rows]
    cls.index = {r.id: r for r in cls.rows}
    cls.nextid = max((r.id for r in cls.rows if isinstance(r.id, int)), default=0) + 1


class ReconciliationPreservationTests(SimpleTestCase):
    def setUp(self):
        names = ['ModuleAuthoringModule', 'ModuleAuthoringWeek', 'ModuleAuthoringComponent',
                 'LearnerProfile', 'LearnerProgressEntry', 'LearnerTrainingPlanModule',
                 'LearnerTrainingPlanWeek', 'LearnerTrainingPlanComponent']
        self.models = {name: model(name) for name in names}
        self.enterContext(patch.multiple(service, **self.models))
        self.enterContext(patch.object(service.transaction, 'atomic', side_effect=lambda **kw: nullcontext()))
        setrows(service.LearnerProfile, [{'id': 1}])
        setrows(service.ModuleAuthoringModule, [{'id': 'old'}, {'id': 'new'}])
        # The historical content no longer exists in current Curriculum.
        setrows(service.ModuleAuthoringWeek, [{'id': 'new-w', 'module_catalogue_id': 'new'}])
        setrows(service.ModuleAuthoringComponent, [{'id': 'new-c', 'week_id': 'new-w', 'module_catalogue_id': 'new', 'status': 'active'}])
        setrows(service.LearnerTrainingPlanModule, [{'id': 10, 'learner_id': 1, 'curriculum_module_id': 'old', 'position': 7}])
        setrows(service.LearnerTrainingPlanWeek, [{'id': 20, 'plan_module_id': 10, 'curriculum_week_id': 'old-w', 'position': 9}])
        setrows(service.LearnerTrainingPlanComponent, [{'id': 30, 'plan_week_id': 20, 'curriculum_component_id': 'old-c', 'position': 12}])
        setrows(service.LearnerProgressEntry, [{'id': 40, 'plan_component_id': 30}])
        self.snapshot = service.training_plan_snapshot(1, using='memory')
        self.new = {'moduleId': 'new', 'weeks': [{'weekId': 'new-w', 'components': [{'componentId': 'new-c'}]}]}

    def write(self, plan, version=None, authorization=None):
        return service.reconcile_training_plan(1, plan, using='memory', reorder=False,
            expected_version=version or self.snapshot.plan_version,
            authorization=authorization or service.TrainingPlanAuthorization.for_staff())

    def test_append_preserves_complete_historical_tree_ids_positions_and_progress(self):
        before = copy.deepcopy(self.snapshot.plan[0])
        progress = copy.deepcopy(service.LearnerProgressEntry.rows[0].__dict__)
        result = self.write([self.new, *self.snapshot.plan])
        self.assertEqual(result.plan[0], before)
        self.assertEqual(result.plan[1]['position'], 8)
        self.assertEqual(service.LearnerProgressEntry.rows[0].__dict__, progress)
        for changes in result.changes.values():
            self.assertEqual(changes, {'created': 1, 'deleted': 0, 'moved': 0})
        repeated = self.write([self.new, *self.snapshot.plan], result.plan_version)
        self.assertFalse(repeated.changed)
        self.assertEqual(repeated.plan_version, result.plan_version)
        with self.assertRaises(service.TrainingPlanVersionConflict):
            self.write([self.new, *self.snapshot.plan])

    def test_omitting_historical_progress_is_rejected_before_any_mutation(self):
        with self.assertRaises(service.TrainingPlanDependencyConflict):
            self.write([])
        self.assertEqual(service.training_plan_snapshot(1, using='memory'), self.snapshot)

    def test_bulk_children_keep_parent_ids_and_positions_across_weeks(self):
        weeks = [dict(id=f'new-w-{i}', module_catalogue_id='new') for i in range(2)]
        components = [dict(id=f'new-c-{i}', week_id=weeks[i % 2]['id'],
                           module_catalogue_id='new', status='active') for i in range(2501)]
        setrows(service.ModuleAuthoringWeek, weeks)
        setrows(service.ModuleAuthoringComponent, components)
        addition = {'moduleId': 'new', 'weeks': [
            {'weekId': w['id'], 'components': [{'componentId': c['id']} for c in components if c['week_id'] == w['id']]}
            for w in weeks]}
        result = self.write([*self.snapshot.plan, addition])
        self.assertEqual(result.plan[0], self.snapshot.plan[0])
        created = result.plan[1]
        self.assertEqual(created['position'], 8)
        self.assertEqual([w['position'] for w in created['weeks']], [1, 2])
        for week in created['weeks']:
            self.assertEqual([c['position'] for c in week['components']], list(range(1, len(week['components']) + 1)))
            self.assertTrue(all(service.LearnerTrainingPlanComponent.index[c['id']].plan_week_id == week['id']
                                for c in week['components']))
        self.assertEqual(service.LearnerTrainingPlanModule.save_calls, 1)
        self.assertEqual(service.LearnerTrainingPlanModule.bulk_calls, [])
        self.assertEqual(service.LearnerTrainingPlanWeek.save_calls, 0)
        self.assertEqual(service.LearnerTrainingPlanComponent.save_calls, 0)
        self.assertEqual(service.LearnerTrainingPlanComponent.bulk_calls, [(2501, 1000)])
        self.assertFalse(self.write([*self.snapshot.plan, addition], result.plan_version).changed)
        self.assertEqual(service.LearnerTrainingPlanComponent.bulk_calls, [(2501, 1000)])

    def test_explicit_reorder_retains_ids_and_remains_idempotent(self):
        desired = [self.new, *self.snapshot.plan]
        result = service.reconcile_training_plan(1, desired, using='memory', reorder=True,
            expected_version=self.snapshot.plan_version, authorization=service.TrainingPlanAuthorization.for_staff())
        self.assertEqual([m['moduleId'] for m in result.plan], ['new', 'old'])
        retained = result.plan[1]
        self.assertEqual((retained['id'], retained['weeks'][0]['id'], retained['weeks'][0]['components'][0]['id']), (10, 20, 30))
        self.assertEqual(service.LearnerProgressEntry.rows[0].plan_component_id, 30)
        again = service.reconcile_training_plan(1, desired, using='memory', reorder=True,
            expected_version=result.plan_version, authorization=service.TrainingPlanAuthorization.for_staff())
        self.assertFalse(again.changed)

    def test_invalid_curriculum_rejects_before_bulk_mutations(self):
        broken = copy.deepcopy(self.new)
        broken['weeks'][0]['components'][0]['componentId'] = 'absent'
        with self.assertRaises(service.TrainingPlanValidationError):
            self.write([*self.snapshot.plan, broken])
        self.assertEqual(service.training_plan_snapshot(1, using='memory'), self.snapshot)
        self.assertEqual(service.LearnerTrainingPlanComponent.bulk_calls, [])
        self.assertEqual(service.LearnerTrainingPlanModule.save_calls, 0)

    def test_curriculum_move_does_not_authorize_historical_reparenting(self):
        setrows(service.ModuleAuthoringComponent, [
            {'id': 'old-c', 'week_id': 'new-w', 'module_catalogue_id': 'new', 'status': 'active'},
        ])
        requested = [self.snapshot.plan[0], {'moduleId': 'new', 'weeks': [
            {'weekId': 'new-w', 'components': [{'componentId': 'old-c'}]},
        ]}]
        requested = copy.deepcopy(requested)
        requested[0]['weeks'][0]['components'] = []
        with self.assertRaises(service.TrainingPlanReparentingConflict):
            self.write(requested)
        self.assertEqual(service.training_plan_snapshot(1, using='memory'), self.snapshot)

    def test_cross_learner_and_missing_authorization_fail_before_mutation(self):
        for authorization in (None, service.TrainingPlanAuthorization.for_learner(2)):
            with self.subTest(authorization=authorization), self.assertRaises(service.TrainingPlanAuthorizationError):
                service.reconcile_training_plan(1, [], authorization=authorization, using='memory')
        self.assertEqual(service.training_plan_snapshot(1, using='memory'), self.snapshot)

    def test_adapter_retains_history_and_skips_all_effects_on_repeat(self):
        learner = SimpleNamespace(pk=99)
        with patch.object(learning_plan, 'TRAINING_PLAN_DATABASE', 'memory'), patch.object(
            learning_plan, '_canonical_profile_for', return_value=SimpleNamespace(id=1)
        ), patch.object(learning_plan, '_canonical_tree_for_modules', return_value=[self.new]) as hydrate, patch.object(
            learning_plan, '_compatibility_projection', side_effect=AssertionError('legacy read')
        ), patch.object(learning_plan, '_write_compatibility_projection', side_effect=AssertionError('legacy write')), patch.object(
            learning_plan.transaction, 'on_commit'
        ) as callback:
            _, result, tree = learning_plan.reconcile_canonical_module_selection(learner, ['old', 'new'],
                authorization=service.TrainingPlanAuthorization.for_staff(), expected_version=self.snapshot.plan_version)
            self.assertEqual(tree[0], self.snapshot.plan[0])
            self.assertEqual(callback.call_count, 1)
            hydrate.assert_called_once_with(['new'])
            callback.reset_mock()
            _, repeated, _ = learning_plan.reconcile_canonical_module_selection(learner, ['old', 'new'],
                authorization=service.TrainingPlanAuthorization.for_staff(), expected_version=result.plan_version)
            self.assertFalse(repeated.changed)
            callback.assert_not_called()
