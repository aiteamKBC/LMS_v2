"""Studio's selected-component prerequisite; default quiz reads are unchanged."""
from .learner_detail import ActivityComponentNotFound, build_learner_detail


def read_studio_quiz_requirements(source, pk, component_id, quiz_id):
    detail = build_learner_detail(
        source, pk, compact=True, read_only=True, quiz_view=True,
        activity_component_id=component_id, optimize_quiz_read=True,
        selected_quiz_only=True,
    )
    matches = [c for c in detail['components']
               if c.get('componentId') == component_id and c.get('isQuiz') is True
               and str((c.get('quizMeta') or {}).get('quizId')) == str(quiz_id)]
    if len(matches) != 1:
        raise ActivityComponentNotFound()
    component = matches[0]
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
