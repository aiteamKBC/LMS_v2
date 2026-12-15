"""Only assigned canonical identities can become click actions; never URLs."""
from .recommendations import is_learning, presentation_type
def destination(context, target_type, target_id):
    if target_type == 'week' and target_id == context['weekId']:
        return dict(kind='week', componentId=context.get('_physicalWeekId') or context['weekId'],
            moduleId=context['moduleId'], weekId=context['weekId'], label='Open selected week')
    if target_type == 'activity':
        activity = next((a for a in context['activities'] if a['id'] == target_id and a['available']), None)
        if activity and is_learning(activity):
            kind = presentation_type(activity)
            labels = {'reading': 'Open Reading Room', 'quiz': 'Open Quiz',
                      'video': 'Open Video', 'audio': 'Open Audio',
                      'powerpoint': 'Open Slides', 'reflection': 'Open Reflection'}
            return dict(kind='activity', componentId=activity['id'],
                moduleId=context['moduleId'], weekId=context['weekId'],
                label='Open Tutor Conversation' if activity.get('tutorConversation')
                    else labels.get(kind, 'Open ' + activity['title']))
    elif target_type == 'point':
        point = next((p for p in context['learningPoints'] if p['id'] == target_id), None)
        member = next((a for cid in point['componentIds'] for a in context['activities']
                       if a['id'] == cid and a['available'] and is_learning(a)), None) if point else None
        if member:
            return dict(kind='point', componentId=member['id'],
                moduleId=context['moduleId'], weekId=context['weekId'], label='Open ' + point['title'])
    return None
