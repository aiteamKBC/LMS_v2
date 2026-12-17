"""Current programme assignment decisions, owned by the canonical learner.

Progress acceptance is an hours/evidence input, not a tutor decision. A linked
reflection and a direct component save resolve through the same owned plan.
"""
from curriculum_api.canonical_read_sql import current_status_sql

from .submission_visibility import VISIBLE_SUBMISSION_SQL


def current_assignment_submissions_sql():
    """A relation retaining submission fields plus the resolved component ID.

    Explicit Progress/plan links must agree with the owner and activity. Missing
    Progress is allowed for a saved draft or submission; a deleted linked row
    is not. Link-status labels never substitute for these relationships.
    """
    return f'''(SELECT submission.*,c.id AS canonical_component_id
        FROM "Learner".learning_reflection_submissions submission
        JOIN "Learner".learners owner ON owner.id=submission.learner_id
          AND owner.learner_type=submission.learner_kind
        LEFT JOIN "Learner".learner_progress_entries progress
          ON progress.id=submission.progress_entry_id
        LEFT JOIN "Learner".learner_training_plan_components linked_plan
          ON linked_plan.id=coalesce(submission.plan_component_id,progress.plan_component_id)
        JOIN curriculum.components c ON c.id=coalesce(linked_plan.curriculum_component_id,
          progress.curriculum_component_fk,nullif(submission.component_ref,''),submission.activity_id)
        WHERE lower(btrim(submission.activity_type))='assignment'
          AND lower(btrim(c.type))='assignment' AND {current_status_sql('c')}
          AND {VISIBLE_SUBMISSION_SQL}
          AND (submission.progress_entry_id IS NULL OR (
            progress.learner_id=owner.id AND progress.deleted_at IS NULL
            AND progress.free_course_ref IS NULL AND progress.free_component_ref IS NULL
            AND (progress.curriculum_component_fk IS NULL OR progress.curriculum_component_fk=c.id)))
          AND (nullif(submission.component_ref,'') IS NULL OR submission.component_ref=c.id)
          AND (submission.plan_component_id IS NULL OR progress.plan_component_id IS NULL
               OR submission.plan_component_id=progress.plan_component_id)
          AND EXISTS (
            SELECT 1 FROM "Learner".learner_training_plan_components pc
            JOIN "Learner".learner_training_plan_weeks pw ON pw.id=pc.plan_week_id
            JOIN "Learner".learner_training_plan_modules pm ON pm.id=pw.plan_module_id
            JOIN curriculum.modules m ON m.module_catalogue_id=pm.curriculum_module_id
            JOIN curriculum.weeks saved_week ON saved_week.id=pw.curriculum_week_id
              AND saved_week.module_catalogue_id=m.module_catalogue_id
            JOIN curriculum.weeks current_week ON current_week.id=c.week_id
              AND current_week.module_catalogue_id=m.module_catalogue_id
            WHERE pm.learner_id=owner.id AND pm.retired_at IS NULL
              AND pc.curriculum_component_id=c.id AND c.module_catalogue_id=m.module_catalogue_id
              AND (coalesce(submission.plan_component_id,progress.plan_component_id) IS NULL
                   OR pc.id=coalesce(submission.plan_component_id,progress.plan_component_id))
              AND {current_status_sql('m')} AND {current_status_sql('saved_week')}
              AND {current_status_sql('current_week')}
              AND (current_week.id=saved_week.id OR EXISTS (
                SELECT 1 FROM "Learner".learner_training_plan_weeks moved
                WHERE moved.plan_module_id=pm.id AND moved.curriculum_week_id=current_week.id))
          ))'''


def decision_order_sql(alias):
    """Match the existing topic verdict precedence, with a stable final tie."""
    from .assignment_topics import STATUS_PRIORITY

    cases = ' '.join(f"WHEN '{status}' THEN {priority}" for status, priority in STATUS_PRIORITY.items())
    return (f'CASE {alias}.status {cases} ELSE 0 END DESC, '
            f'{alias}.reviewed_at DESC NULLS LAST, {alias}.submitted_at DESC NULLS LAST, {alias}.id')
