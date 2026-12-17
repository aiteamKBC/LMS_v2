"""Weekly awards use assigned Point membership and canonical activity completion."""
import re

from curriculum_api.web_week_points import read_configurations
from .activity_requirements import has_required_hours
from .dashboard_weekly import read_dashboard_weekly
from .risk_studio import RISK_MODULES
from .weekly_presentation import STAKEHOLDER_MODULES


def parse_week_ref(ref):
    match = re.fullmatch(r'week:([-\w.]+):([-\w.]+)', ref)
    if not match or len(ref) > 180:
        raise ValueError('Unknown week.')
    return match.groups()


def point_progress(selected, configuration):
    """A nonempty set of required Point activities must all be completed.

    Overview, case-study and miscellaneous containers are not lesson Points.
    Membership is intersected with the learner's assigned selected-week rows;
    optional activities and duplicated memberships cannot change the denominator.
    """
    containers = {'live & overview', "week's case study", 'weekly case study', 'other assigned activities'}
    editorial = configuration.get('moduleId') in STAKEHOLDER_MODULES | RISK_MODULES

    def lesson_point(point):
        title = point['title'].strip().lower().replace('\u2019', "'")
        # Match Studio's weeklyContainer partition for every supported week.
        # These are display containers, not additional certificate prerequisites.
        return title not in containers and not (editorial and (
            title == 'live & week overview' or title.startswith("week's case study:")))

    members = {str(cid) for point in configuration.get('points', [])
               if lesson_point(point)
               for cid in point['componentIds']}
    required = {str(row['id']): row for row in selected['activities']
                if str(row['id']) in members and has_required_hours(row.get('expectedHours'))}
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
    if not configuration or str(configuration['moduleId']) != module_id:
        configuration = {'points': []}
    module = next(row for row in payload['modules'] if str(row['id']) == module_id)
    return {**point_progress(selected, configuration), 'moduleRef': ref,
            'moduleTitle': f"{module['title']} · Week {week['weekNumber']} — {week['title']}"}
