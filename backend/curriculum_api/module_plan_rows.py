"""Canonical assignment writes that retain unrelated rows and historical progress.

The normalized learner-plan hierarchy is authoritative. No JSON plan, title CSV,
schema detection, or delete-and-rebuild mirror participates in these writes.
"""
from django.db import transaction

from learner_api import learning_plan as plans
from learner_api.models import LearnerProfile, LearnerTrainingPlanModule
from learner_api.training_plan_writes import (
    TrainingPlanAuthorization, TrainingPlanConflict,
    reconcile_training_plan, training_plan_snapshot,
)


def profile_for(learner):
    profiles = list(LearnerProfile._base_manager.using(plans.TRAINING_PLAN_DATABASE)
                    .only('id', 'enrolment_id').filter(enrolment_id=learner.pk)[:2])
    if len(profiles) != 1:
        raise TrainingPlanConflict(
            'canonical_learner_profile_required',
            'Exactly one linked learner profile is required to change assignments.',
        )
    return profiles[0]


def has_plan_rows(profile):
    return profile is not None and LearnerTrainingPlanModule._base_manager.using(
        plans.TRAINING_PLAN_DATABASE).filter(learner_id=profile.pk).exists()


def has_module_row(profile, module_id):
    return profile is not None and LearnerTrainingPlanModule._base_manager.using(
        plans.TRAINING_PLAN_DATABASE).filter(
            learner_id=profile.pk, curriculum_module_id=module_id).exists()


def save_assignment(learner, *, add_ids=(), remove_ids=(), inherited_ids=(), tree_cache=None):
    """Reconcile target modules; retain every unrelated canonical child unchanged.

    For an untouched plan with no saved rows, callers supply the existing
    canonical placement membership. Its materialization prevents selecting one
    new module from silently dropping the learner's other inherited modules.
    """
    profile = profile_for(learner)
    snapshot = training_plan_snapshot(profile.pk, using=plans.TRAINING_PLAN_DATABASE)
    current = list(snapshot.plan)
    remove_ids = set(remove_ids)
    current_ids = {module['moduleId'] for module in current}
    baseline_ids = list(inherited_ids) if not current else []
    new_ids = [value for value in dict.fromkeys([*baseline_ids, *add_ids])
               if value not in current_ids and value not in remove_ids]
    desired = [module for module in current if module['moduleId'] not in remove_ids]
    cache = tree_cache if tree_cache is not None else {}
    missing = [value for value in new_ids if value not in cache]
    if missing:
        cache.update({row['moduleId']: row for row in plans._canonical_tree_for_modules(missing)})
    desired.extend(cache[value] for value in new_ids)
    if remove_ids and not desired:
        raise TrainingPlanConflict(
            'empty_training_plan_not_allowed',
            'A Training Plan must contain at least one module. Assign a replacement before removing the last module.',
        )
    result = reconcile_training_plan(
        profile.pk, desired, authorization=TrainingPlanAuthorization.for_staff(),
        expected_version=snapshot.plan_version, using=plans.TRAINING_PLAN_DATABASE,
    )
    if result.changed:
        transaction.on_commit(
            lambda: plans._invalidate_training_plan_caches(learner),
            using=plans.TRAINING_PLAN_DATABASE,
        )
    return result.changed


def add_module_row(profile, module):
    """Compatibility entry point using canonical reconciliation, never raw inserts."""
    if profile is None:
        raise TrainingPlanConflict('canonical_learner_profile_required', 'A learner profile is required.')
    snapshot = training_plan_snapshot(profile.pk, using=plans.TRAINING_PLAN_DATABASE)
    module_id = str(module.get('moduleId') or '').strip()
    if any(row['moduleId'] == module_id for row in snapshot.plan):
        return False
    desired = [*snapshot.plan, *plans._canonical_tree_for_modules([module_id])]
    return reconcile_training_plan(
        profile.pk, desired, authorization=TrainingPlanAuthorization.for_staff(),
        expected_version=snapshot.plan_version, using=plans.TRAINING_PLAN_DATABASE,
    ).changed


def remove_module_rows(profile, module_id):
    """Compatibility entry point; the service protects historical progress rows."""
    if profile is None:
        return False
    snapshot = training_plan_snapshot(profile.pk, using=plans.TRAINING_PLAN_DATABASE)
    desired = [row for row in snapshot.plan if row['moduleId'] != module_id]
    if len(desired) == len(snapshot.plan):
        return False
    if not desired:
        raise TrainingPlanConflict('empty_training_plan_not_allowed', 'A Training Plan must contain at least one module.')
    return reconcile_training_plan(
        profile.pk, desired, authorization=TrainingPlanAuthorization.for_staff(),
        expected_version=snapshot.plan_version, using=plans.TRAINING_PLAN_DATABASE,
    ).changed
