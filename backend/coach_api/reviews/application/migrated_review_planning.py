"""LMS-local target planning for editable imported MCM and Progress Reviews."""

from curriculum_api.review_management.domain.target_planning import validate_outcomes, validate_targets


FAMILIES = frozenset({'MCM', 'PR', 'PR_SKILLS_RADAR'})
STATE_KEY = 'reviewPlanning'
MCM_FOCUS = 'next month focus'
MCM_EVIDENCE = 'expected evidence next month'
PR_FOCUS = 'agreed progress targets & actions from this review'


def planning_fields(sections, family):
    if family not in FAMILIES:
        return None
    for section in sections or []:
        fields = {str(field.get('title') or field.get('label') or '').strip().rstrip(' .:').casefold(): field
                  for field in section.get('fields', [])}
        if family == 'MCM' and MCM_FOCUS in fields and MCM_EVIDENCE in fields:
            return fields[MCM_FOCUS], fields[MCM_EVIDENCE]
        if family != 'MCM' and PR_FOCUS in fields:
            return fields[PR_FOCUS], None
    return None


def legacy_targets(sections, answers, family, *, historical=False):
    found = planning_fields(sections, family)
    if not found:
        return []
    focus_field, evidence_field = found
    def value(field):
        if field is None:
            return ''
        raw = field.get('value') if historical else answers.get(field.get('key') or field.get('id'))
        return raw.strip() if isinstance(raw, str) and raw.strip() != 'EMPTY_STRING' else ''
    focus, evidence = value(focus_field), value(evidence_field)
    return [{'id': 'legacy-next-target', 'focus': focus, 'evidence': evidence, 'dueAt': None}] if focus or evidence else []


def stored_planning(overlay):
    state = (getattr(overlay, 'meeting_intelligence', None) or {}).get(STATE_KEY)
    return state if isinstance(state, dict) else {}


def planning_response(overlay, family):
    if family not in FAMILIES:
        return None
    state = stored_planning(overlay)
    targets = state.get('targets') if isinstance(state.get('targets'), list) else []
    previous = state.get('previous') if isinstance(state.get('previous'), dict) else {}
    return {
        'targets': targets,
        'legacyTargets': legacy_targets(overlay.template_snapshot.get('sections'), overlay.answers or {}, family) if not targets else [],
        'previousInstanceId': previous.get('previousInstanceId'),
        'previousTargets': previous.get('targets') if isinstance(previous.get('targets'), list) else [],
        'previousOutcomes': previous.get('statuses') if isinstance(previous.get('statuses'), dict) else {},
    }


def validate_planning(value, *, family=None, previous_id=None, previous_targets=None, completing=False):
    if not isinstance(value, dict):
        raise ValueError('Review planning must be an object.')
    targets = validate_targets(value.get('targets'), require_complete=completing)
    if completing and not targets:
        raise ValueError('Add a target with focus, expected evidence and target month before submitting this review.')
    previous_targets = previous_targets or []
    outcomes = value.get('previousOutcomes')
    if previous_id:
        if outcomes is None:
            outcomes = {'previousInstanceId': previous_id, 'statuses': {}}
        outcomes = validate_outcomes(outcomes, previous_id=previous_id,
                                     target_ids=[target['id'] for target in previous_targets], review_label='review')
    elif outcomes not in (None, {}, {'previousInstanceId': None, 'statuses': {}}):
        raise ValueError('There is no previous review for these target outcomes.')
    return {'targets': targets, 'previous': {
        'previousInstanceId': previous_id, 'targets': previous_targets,
        'statuses': outcomes['statuses'] if previous_id else {},
    }}


def store_planning(overlay, planning):
    overlay.meeting_intelligence = {**(overlay.meeting_intelligence or {}), STATE_KEY: planning}
