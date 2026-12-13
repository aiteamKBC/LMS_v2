"""Canonical reader/storage doubles for editor presentation tests.

The endpoint, request validation, authorization and module expansion remain real.
Actual reconciliation/locking is covered by tests_training_plan_writes_postgres.
"""
from contextlib import ExitStack, contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import patch


@contextmanager
def canonical_editor_fixture(learner, catalogue, assigned, *, preset, extra=None, own=None):
    from . import learning_plan as editor

    profile = SimpleNamespace(id=55, enrolment_id=learner.pk)
    snapshot = SimpleNamespace(plan=tuple(assigned), plan_version='fixture-v1')
    by_id = {row['moduleId']: row for row in catalogue}
    by_id.update(extra or {})

    def store(owner_id, plan, **kwargs):
        assert owner_id == profile.id
        snapshot.plan = tuple(plan)
        return SimpleNamespace(plan=snapshot.plan, plan_version='fixture-v2', changed=True)

    with ExitStack() as stack:
        def mock(name, **kwargs):
            return stack.enter_context(patch.object(editor, name, **kwargs))
        model = mock('EnrolmentUser')
        model.all_learners.defer.return_value.get.return_value = learner
        model.all_learners.using.return_value.defer.return_value.get.return_value = learner
        mock('_canonical_profile_for', return_value=profile)
        mock('training_plan_snapshot', return_value=snapshot)
        mock('learner_programme_modules', return_value=catalogue if own is None else own)
        mock('learner_group_module_ids', return_value=preset)
        mock('_all_modules', return_value=catalogue)
        mock('_modules_by_id', side_effect=lambda ids, **kw: {i: by_id[i] for i in ids if i in by_id})
        mock('_canonical_free_course_assignment_ids', return_value=[])
        modules = stack.enter_context(patch.object(editor.ModuleAuthoringModule._base_manager, 'using'))
        modules.return_value.in_bulk.side_effect = lambda ids: {
            i: SimpleNamespace(pk=i) for i in ids if i in by_id}
        weeks = stack.enter_context(patch.object(editor.ModuleAuthoringWeek._base_manager, 'using'))
        weeks.return_value.filter.return_value.only.return_value.order_by.return_value = []
        mock('reconcile_training_plan', side_effect=store)
        stack.enter_context(patch.object(editor.transaction, 'atomic', side_effect=lambda **kw: nullcontext()))
        stack.enter_context(patch.object(editor.transaction, 'on_commit'))
        yield snapshot
