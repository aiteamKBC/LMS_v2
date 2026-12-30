"""Identity-based Free Course separation for programme chart projections."""
from django.db import connections

from .my_learning import free_course_exclusions, historical_free_course_ids


def without_free_course_modules(rows, learner_id):
    """Keep programme rows using My Courses' verified learner/course identities."""
    if not rows:
        return rows
    identities = set()
    legacy = {}
    for row in rows:
        identity = str(row['id'])
        module_id = row.get('moduleId')
        if module_id:
            identities.add(str(module_id))
        if identity.startswith('legacy:'):
            card = legacy.setdefault(identity, {'id': identity, 'source': 'legacy'})
            if module_id:
                card['moduleId'] = str(module_id)
        else:
            identities.add(identity.removeprefix('current:'))
    with connections['enrolment'].cursor() as cursor:
        free_ids, legacy_refs = free_course_exclusions(
            cursor, learner_id, sorted(identities),
            [identity.removeprefix('legacy:') for identity in legacy],
        )
    hidden_subjects = {f'legacy:{ref}' for ref in legacy_refs}
    # Also retain My Courses' explicit historical Free Course classifications,
    # including imported courses whose original catalogue module was removed.
    hidden_subjects.update(historical_free_course_ids(list(legacy.values())))
    for row in rows:
        identity = str(row['id'])
        if (identity.removeprefix('current:') in free_ids
                or str(row.get('moduleId') or '') in free_ids):
            hidden_subjects.add(identity)
    return [row for row in rows if str(row['id']) not in hidden_subjects]


def without_free_course_charts(payload, source):
    """Filter Overview's two collections together without changing metrics/history."""
    rows = [*payload.get('modules', []), *payload.get('programme', [])]
    if not rows:
        return payload
    visible = {str(row['id']) for row in without_free_course_modules(rows, source._canonical_profile['id'])}
    return {**payload, **{
        section: [row for row in payload[section] if str(row['id']) in visible]
        for section in ('modules', 'programme') if section in payload
    }}
