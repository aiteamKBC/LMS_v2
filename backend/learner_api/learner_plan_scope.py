"""Read-only ownership and visibility for the learner's plan routes."""
from curriculum_api.canonical_read_sql import current_status_sql


def scoped_plan(plan, rows):
    """Retain whole assigned modules, with children under their exact parent."""
    modules = {str(module) for module, _, _ in rows}
    weeks = {(str(module), str(week)) for module, week, _ in rows if week is not None}
    components = {(str(module), str(week), str(component))
                  for module, week, component in rows if component is not None}
    return [{**module, 'weeks': [
        {**week, 'components': [component for component in week.get('components', [])
            if (str(module['moduleId']), str(week['weekId']), str(component.get('componentId'))) in components]}
        for week in module.get('weeks', [])
        if (str(module['moduleId']), str(week.get('weekId'))) in weeks]}
        for module in plan if str(module.get('moduleId')) in modules]


def read_scope(cursor, learner_id, *, active_only):
    """An empty module/week stays assigned; a child cannot promote its parent."""
    # Keep the saved ownership tuple for scoped_plan. The content resolver
    # displays moved activities in their current week. Both weeks must
    # belong to this same plan module and pass the requested visibility.
    cursor.execute(f'''WITH eligible_weeks AS (
            SELECT id,module_catalogue_id FROM curriculum.weeks cw
            {'WHERE ' + current_status_sql('cw') if active_only else ''}
        )
        SELECT m.module_catalogue_id,w.id,c.id
        FROM "Learner".learner_training_plan_modules pm
        JOIN curriculum.modules m ON m.module_catalogue_id=pm.curriculum_module_id
        LEFT JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
        LEFT JOIN eligible_weeks w ON w.id=pw.curriculum_week_id
          AND w.module_catalogue_id=m.module_catalogue_id
        LEFT JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
          {'AND pc.retired_at IS NULL' if active_only else ''}
        LEFT JOIN curriculum.components c ON c.id=pc.curriculum_component_id
          AND c.module_catalogue_id=m.module_catalogue_id
          AND (c.week_id=w.id OR (w.id IS NOT NULL AND EXISTS (
              SELECT 1 FROM "Learner".learner_training_plan_weeks target
              JOIN eligible_weeks current_week ON current_week.id=target.curriculum_week_id
              WHERE target.plan_module_id=pm.id AND current_week.id=c.week_id
                AND current_week.module_catalogue_id=m.module_catalogue_id
          )))
          {'AND ' + current_status_sql('c') if active_only else ''}
        WHERE pm.learner_id=%s
          {'AND pm.retired_at IS NULL' if active_only else ''}
          {'AND ' + current_status_sql('m') if active_only else ''}
        ORDER BY pm.position,pm.id,pw.position,pw.id,pc.position,pc.id''', [learner_id])
    return cursor.fetchall()
