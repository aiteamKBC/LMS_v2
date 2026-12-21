"""Read the programme/cohort/group/module options a form can be scoped to.

Moved from engagement_api/feedback.py unchanged.
"""
from django.db import DatabaseError, connection
from engagement_api.feedback_forms.domain.form_rules import CurriculumScopeUnavailable
from engagement_api.feedback_forms.domain.value_parsing import _clean


CURRICULUM_SCOPE_SQL = '''
    select p.programme_id,p.name,c.cohort_id,c.cohort_name,g.group_id,g.group_name,
           m.module_catalogue_id,m.title
    from curriculum.modules m
    inner join curriculum.groups g on g.group_id=m.group_id
    inner join curriculum.cohorts c on c.cohort_id=g.cohort_id
    inner join curriculum.programmes p on p.programme_id=c.programme_id
    where lower(btrim(coalesce(p.status,'')))<>'inactive'
      and lower(btrim(coalesce(c.status,'')))<>'inactive'
      and lower(btrim(coalesce(g.status,'')))<>'inactive'
      and lower(btrim(coalesce(m.status,'')))<>'inactive'
      and lower(coalesce(p.status,'active'))<>'archived'
      and lower(coalesce(c.status,'active'))<>'archived'
    order by p.name,c.cohort_name,g.group_name,m.title
'''


def _curriculum_scope_options():
    """Return the active curriculum hierarchy without building the full bundle.

    The curriculum overview also calculates reporting, learner, KSB and session
    data. Feedback only needs four identifiers and labels, so using that payload
    here made this small dropdown request wait for unrelated curriculum work.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute(CURRICULUM_SCOPE_SQL)
            rows = cursor.fetchall()
    except DatabaseError as exc:
        raise CurriculumScopeUnavailable from exc

    options = {'programmes': [], 'cohorts': [], 'groups': [], 'modules': []}
    seen = {key: set() for key in options}
    for programme_id, programme_name, cohort_id, cohort_name, group_id, group_name, module_id, module_name in rows:
        programme_id, cohort_id = _clean(programme_id), _clean(cohort_id)
        group_id, module_id = _clean(group_id), _clean(module_id)
        if not all((programme_id, cohort_id, group_id, module_id)):
            continue
        keys = {
            'programmes': programme_id.casefold(),
            'cohorts': cohort_id.casefold(),
            'groups': group_id.casefold(),
            'modules': (group_id.casefold(), module_id.casefold()),
        }
        values = {
            'programmes': {'id': programme_id, 'name': _clean(programme_name)},
            'cohorts': {'id': cohort_id, 'name': _clean(cohort_name), 'programmeId': programme_id},
            'groups': {
                'id': group_id, 'name': _clean(group_name),
                'programmeId': programme_id, 'cohortId': cohort_id,
            },
            'modules': {
                'id': module_id, 'name': _clean(module_name), 'programmeId': programme_id,
                'cohortId': cohort_id, 'groupId': group_id,
            },
        }
        for kind in options:
            if keys[kind] not in seen[kind]:
                seen[kind].add(keys[kind])
                options[kind].append(values[kind])
    return options
