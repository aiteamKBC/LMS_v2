"""Deterministic advice over the existing assigned Studio projection.

These selectors never change canonical completion, hours, availability or IDs.
Point materials precede knowledge checks, as in Studio's PointSection. This is
recommendation ordering, not a new restriction on opening/completing an activity.
"""

# Same Essentials sequence as StudioWeeklyPage, using verified weekly roles.
ESSENTIALS = ('song', 'podcast', 'chapter_reading', 'teaching_slides')


def semantic_role(row):
    studio = row.get('studio') or {}
    if studio.get('navigationOnly') is True:
        return 'navigation'
    role = studio.get('weeklyRole')
    if role == 'poster' or studio.get('poster') or row.get('sourceContentType') == 'poster':
        return 'poster'
    if role == 'chapter_overview':
        return 'overview'
    return 'weekly-resource' if role in ESSENTIALS else 'learning'


def is_learning(activity):
    return activity.get('semanticRole', 'learning') not in ('poster', 'navigation', 'overview')


def presentation_type(activity):
    if activity.get('isQuiz'):
        return 'quiz'
    kind = activity['type'].strip().lower()
    return 'audio' if kind in ('podcast', 'audio') else kind


def learning_groups(context):
    """Verified group order, category first appearance, then source order.

    Never infer Point membership from a title or pointNumber. Standalone rows
    retain canonical order. Conflicting memberships do not confer a destination.
    """
    rows = [a for a in context['activities'] if is_learning(a)]
    weekly = [a for role in ESSENTIALS for a in rows
              if a.get('semanticRole') == 'weekly-resource' and a.get('weeklyRole') == role]
    claimed = {a['id'] for a in weekly}
    memberships = {a['id']: [p for p in context['learningPoints'] if a['id'] in p['componentIds']] for a in rows}
    ambiguous = {cid for cid, points in memberships.items() if len(points) > 1}
    groups = [('Weekly learning resources', [a]) for a in weekly]
    for point in context['learningPoints']:
        members = [a for a in rows if a['id'] in point['componentIds'] and a['id'] not in claimed | ambiguous]
        if not members:
            continue
        categories = list(dict.fromkeys(presentation_type(a) for a in members if not a['isQuiz']))
        ordered = [a for category in categories for a in members if presentation_type(a) == category]
        ordered += [a for a in members if a['isQuiz']]
        groups.append((point['title'], ordered))
        claimed.update(a['id'] for a in members)
    groups.extend(('Assigned learning activities', [a]) for a in rows if a['id'] not in claimed | ambiguous)
    return groups, ambiguous


def recommend(context):
    """Return one eligible activity and its reason, or an honest empty state."""
    rows = [a for a in context['activities'] if is_learning(a)]
    progress = context.get('_weekProgress') or {}
    if progress.get('progress') == 100:
        return None, 'The selected week is recorded as complete. No next learning activity is recommended; certificate eligibility is checked separately.'
    unfinished = [a for a in rows if a['status'] != 'completed']
    if not unfinished:
        return None, 'There are no unfinished learning activities in this week. Posters and navigation guidance are not learning recommendations; certificate eligibility is checked separately.'
    required = [a for a in unfinished if a['required']]
    pool = {a['id'] for a in required or unfinished}
    groups, ambiguous = learning_groups(context)
    for title, members in groups:
        # Required materials in this verified Point precede its knowledge check,
        # including when one of those materials is currently unavailable.
        outstanding_materials = [a for a in members if a['required'] and not a['isQuiz'] and a['status'] != 'completed']
        eligible = [a for a in members if a['id'] in pool and a['available']
                    and a['status'] in ('not-started', 'in-progress')
                    and not (a['isQuiz'] and outstanding_materials)]
        if not eligible:
            continue
        active = context.get('activeActivityId')
        chosen = min(enumerate(eligible), key=lambda pair: (
            pair[1]['status'] != 'in-progress', pair[1]['id'] != active, pair[0]))[1]
        requirement = 'required' if chosen['required'] else 'optional'
        if chosen['status'] == 'in-progress':
            reason = f'Continue this {requirement} activity in {title}; it is already in progress.'
        elif chosen['isQuiz'] and len(members) > 1:
            reason = f'The required learning materials in {title} are complete; this is its next {requirement} knowledge check.'
        else:
            reason = f'This is the next unfinished {requirement} activity in {title}, following the existing learning order.'
        if not chosen['required']:
            reason += ' No unfinished required learning activity remains; this resource is supplementary.'
        return chosen, reason
    reason = ('Unfinished required learning activities remain, but none can be recommended now.' if required
              else 'Unfinished optional learning resources remain, but none can be recommended now.')
    if ambiguous & pool:
        reason += ' Some Learning Point memberships could not be uniquely verified.'
    return None, reason + ' Check the week for unavailable content or unfinished learning materials before its knowledge checks.'
