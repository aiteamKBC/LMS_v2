"""Weekly awards require every assigned required activity except posters."""
import re

from curriculum_api.web_week_points import read_configurations
from .activity_requirements import has_required_hours
from .dashboard_weekly import read_dashboard_weekly
from .required_activity_presentation import weekly_poster_id


def parse_week_ref(ref):
    match = re.fullmatch(r'week:([-\w.]+):([-\w.]+)', ref)
    if not match or len(ref) > 180:
        raise ValueError('Unknown week.')
    return match.groups()


def point_progress(selected, configuration):
    """Group placement never exempts required work; only posters are excluded."""
    # week_progress supplies module context only after validating ownership.
    rows = selected['activities'] if configuration.get('moduleId') else []
    poster_id = weekly_poster_id(rows)
    required = {str(row['id']): row for row in rows
                if has_required_hours(row.get('expectedHours'))
                and row['id'] != poster_id
                and row.get('sourceContentType') != 'poster'
                and (row.get('studio') or {}).get('weeklyRole') != 'poster'}
    done = sum(row['status'] == 'completed' for row in required.values())
    total = len(required)
    return dict(trackableDone=done, trackableTotal=total,
                progressPercent=round(done / total * 100, 2) if total else 0,
                finalTestPassed=False, otjHours=selected['summary'].get('otjhHours'))


def week_progress(source, pk, ref):
    module_id, week_id = parse_week_ref(ref)
    # Resolve the physical week within this learner's current owned plan. The
    # certificate identity stays stable if its display slot/date later changes.
    payload = read_dashboard_weekly(source, pk, module_id=module_id,
                                   physical_week_id=week_id, include_actions=False,
                                   module_navigation=True, prefer_current=False, home_projection=True)
    week = next((row for row in payload['weeks']
                 if str(row.get('weekId')) == week_id and str(row['moduleId']) == module_id), None)
    if week is None:
        raise ValueError('Week not found in this learner plan.')
    selected = payload.get('selectedWeek')
    if not selected or selected['weekId'] != week['id']:
        raise ValueError('Week could not be resolved.')
    configuration = read_configurations({week_id}).get(week_id)
    if configuration is None:
        # Unconfigured weeks still show assigned activities in Studio's Other
        # section. Resolve them only from the already authorised week rows.
        configuration = {'moduleId': module_id, 'points': []}
    elif str(configuration['moduleId']) != module_id:
        configuration = {'points': []}
    module = next(row for row in payload['modules'] if str(row['id']) == module_id)
    return {**point_progress(selected, configuration), 'moduleRef': ref,
            'moduleTitle': f"{module['title']} · Week {week['weekNumber']} — {week['title']}"}
