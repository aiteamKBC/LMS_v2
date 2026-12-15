"""Only assigned canonical identities can become click actions; never URLs."""
def destination(context, target_type, target_id):
    if target_type == 'week' and target_id == context['weekId']:
        return dict(kind='week', componentId=context.get('_physicalWeekId') or context['weekId'],
            moduleId=context['moduleId'], weekId=context['weekId'], label='Open selected week')
    if target_type == 'activity':
        activity = next((a for a in context['activities'] if a['id'] == target_id and a['available']), None)
        if activity:
            return dict(kind='activity', componentId=activity['id'],
                moduleId=context['moduleId'], weekId=context['weekId'],
                label='Open Tutor Conversation' if activity.get('tutorConversation')
                    else 'Open Reading Room' if activity['type'] == 'reading' else 'Open ' + activity['title'])
    elif target_type == 'point':
        point = next((p for p in context['learningPoints'] if p['id'] == target_id), None)
        if point and point['componentIds']:
            return dict(kind='point', componentId=point['componentIds'][0],
                moduleId=context['moduleId'], weekId=context['weekId'], label='Open ' + point['title'])
    return None
