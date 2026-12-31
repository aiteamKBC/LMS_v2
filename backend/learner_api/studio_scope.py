"""Studio adapters over main's existing learner assignment and weekly readers.

The dev Studio uses normalized assignment tables. Main still owns assignment
through its existing resolver; never install dev's unrelated data migration or
infer a learner's permission from curriculum visibility alone.
"""
import json

from old_otjh.service import ServiceError
from . import canonical_learning
from .learner_detail import SOURCE_MODELS


def assigned_week(kind, pk, module_id, physical_week_id):
    from .dashboard_weekly import read_dashboard_weekly
    model = SOURCE_MODELS.get(kind)
    owner = canonical_learning.require_profile(pk)
    if model is None or owner['learner_type'] != kind:
        raise ServiceError('Learner not found.', 'not_found', 404)
    source = model.all_learners.filter(pk=pk).first()
    if source is None:
        raise ServiceError('Learner not found.', 'not_found', 404)
    return read_dashboard_weekly(source, pk, module_id=module_id,
        physical_week_id=physical_week_id, home_projection=True,
        module_navigation=True, prefer_current=False, include_actions=False)


def assigned_component_ids(kind, pk, module_id, physical_week_id):
    plan = assigned_week(kind, pk, module_id, physical_week_id)
    return [str(row['id']) for row in (plan.get('selectedWeek') or {}).get('activities', [])]


def add_week_presentation(payload, navigation):
    from .subject_content import clean_text
    from .weekly_presentation import weekly_presentation
    selected = payload['selectedWeek']
    module_id, week_id = navigation['moduleId'], navigation.get('weekId')
    metadata = weekly_presentation(module_id, week_id,
        [row['id'] for row in selected['activities']], studio=True)
    for activity in selected['activities']:
        fields = metadata.get(str(activity['id']), {})
        live = (activity.get('studio') or {}).get('liveSession')
        activity.update(fields)
        if live:
            activity.setdefault('studio', {})['liveSession'] = live
    rows = canonical_learning.query('''SELECT summary,learning_outcomes FROM curriculum.weeks
        WHERE id=%s AND module_catalogue_id=%s''', [week_id, module_id]) if week_id else []
    row = rows[0] if rows else {}
    outcomes = row.get('learning_outcomes') or []
    if isinstance(outcomes, str):
        try:
            outcomes = json.loads(outcomes)
        except ValueError:
            outcomes = []
    selected['introduction'] = clean_text(row.get('summary'))
    selected['learningOutcomes'] = [clean_text(value) for value in outcomes
        if isinstance(value, str) and clean_text(value)] if isinstance(outcomes, list) else []
