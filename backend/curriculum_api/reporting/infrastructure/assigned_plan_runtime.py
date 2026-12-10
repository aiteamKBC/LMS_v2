"""Read-only composition for canonical per-learner authored expectations."""
from curriculum_api.directory.infrastructure.membership_runtime import learner_facts
from curriculum_api.reporting.application.assigned_plans import assigned_plans_for_scope
from curriculum_api.reporting.domain.hours_values import learner_plans_for_scope as build_plans
from learner_api.learning_plans.domain.membership_policy import members_for_lineages


def learner_plans_for_scope(plan, learners):
    return assigned_plans_for_scope(
        plan, learners, read_facts=learner_facts,
        members_for_lineages=members_for_lineages, build_plans=build_plans,
    )
