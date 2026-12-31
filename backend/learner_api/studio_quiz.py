"""Studio's selected-component prerequisite; default quiz reads are unchanged."""
from .learner_detail import build_learner_detail
from old_otjh.service import ServiceError


def read_studio_quiz_requirements(source, pk, component_id, quiz_id):
    from .studio_eligibility import require_studio_module
    module_id = require_studio_module(source.learner_type, pk, source=source)
    detail = build_learner_detail(
        source, pk, compact=True, read_only=True, quiz_view=True,
        activity_component_id=component_id,
    )
    matches = [c for c in detail['components']
               if c.get('componentId') == component_id and c.get('isQuiz') is True
               and str((c.get('quizMeta') or {}).get('quizId')) == str(quiz_id)]
    if len(matches) != 1:
        raise ServiceError('Activity not found in this learner plan.', 'not_found', 404)
    component = matches[0]
    if str(component.get('moduleId')) != module_id:
        raise ServiceError('This activity is unavailable in your current Studio view.', 'not_found', 404)
    # Keep all attempts for this quiz, including earlier component placements:
    # the shared engine uses them for history and its existing retake-time rule.
    detail['quizAttempts'] = [row for row in detail.get('quizAttempts', [])
                             if str(row.get('quizId')) == str(quiz_id)
                             or row.get('componentId') == component_id]
    detail['components'] = matches
    detail['modules'] = [component['module']] if component.get('module') else []
    detail['week'] = [row for row in detail['week']
                      if row.get('moduleId') == component.get('moduleId')
                      and row.get('weekId') == component.get('weekId')]
    for key in ('videoProgress', 'componentProgress', 'retiredQuizComponents'):
        detail[key] = [row for row in detail.get(key, [])
                       if row.get('componentId') == component_id]
    detail['componentMarkingStatus'] = {
        key: value for key, value in detail.get('componentMarkingStatus', {}).items()
        if key == component_id
    }
    detail.pop('activityFeed', None)
    return detail
