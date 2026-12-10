"""Structured targets for native Monthly Coaching Meetings.

The two original free-text questions remain in the Curriculum template and
signed PDFs. Structured targets and follow-up outcomes use reserved answer
keys on the same Review Instance, so they share its lifecycle and audit data.
"""
from datetime import datetime, timezone
import re


TARGETS_KEY = '__mcm_agreed_targets_v1__'
OUTCOMES_KEY = '__mcm_previous_target_outcomes_v1__'
OUTCOME_VALUES = frozenset({'achieved', 'partial', 'not-achieved', 'not-reviewed'})
MAX_TARGETS = 10


def validate_targets(value, *, require_complete=False):
    if not isinstance(value, list) or len(value) > MAX_TARGETS:
        raise ValueError(f'Agreed targets must be a list of at most {MAX_TARGETS} items.')
    result = []
    seen = set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError('Each agreed target must be an object.')
        target_id = item.get('id')
        focus = item.get('focus')
        evidence = item.get('evidence')
        due_at = item.get('dueAt', '')
        due_month = item.get('dueMonth', '')
        if not isinstance(target_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', target_id) or target_id in seen:
            raise ValueError('Each agreed target needs a unique ID.')
        if not isinstance(focus, str) or len(focus.strip()) > 300:
            raise ValueError('Each agreed target focus must be at most 300 characters.')
        if not isinstance(evidence, str) or len(evidence.strip()) > 300:
            raise ValueError('Each expected evidence entry must be at most 300 characters.')
        if not isinstance(due_at, str) or len(due_at) > 40:
            raise ValueError('Each deadline must be a date and time.')
        if not isinstance(due_month, str) or (due_month and not re.fullmatch(r'[1-9][0-9]{3}-(0[1-9]|1[0-2])', due_month)):
            raise ValueError('Choose a valid target month and year.')
        if due_month and due_at:
            raise ValueError('Choose either a target month or an exact deadline.')
        if item.get('dueLocal') and not due_at:
            raise ValueError('Choose a valid UK deadline date and time.')
        if require_complete and (not focus.strip() or not evidence.strip() or not (due_month or due_at)):
            raise ValueError('Complete the focus, expected evidence and target month for every target.')
        instant = None
        if due_at:
            try:
                instant = datetime.fromisoformat(due_at.replace('Z', '+00:00'))
            except ValueError as exc:
                raise ValueError('Choose a valid deadline date and time.') from exc
            if instant.tzinfo is None or instant.utcoffset() is None:
                raise ValueError('Deadline time must include its UTC offset.')
        seen.add(target_id)
        result.append({
            'id': target_id,
            'focus': focus.strip(),
            'evidence': evidence.strip(),
            'dueAt': instant.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z') if instant else '',
            **({'dueMonth': due_month} if due_month else {}),
        })
    return result


def validate_outcomes(value, *, previous_id, target_ids, review_label='MCM'):
    if not isinstance(value, dict) or value.get('previousInstanceId') != previous_id:
        raise ValueError(f'The previous {review_label} changed. Reload this review before recording outcomes.')
    statuses = value.get('statuses')
    if not isinstance(statuses, dict) or len(statuses) > MAX_TARGETS:
        raise ValueError('Previous target outcomes must be an object.')
    if not set(statuses).issubset(set(target_ids)) or any(
        not isinstance(status, str) or status not in OUTCOME_VALUES for status in statuses.values()
    ):
        raise ValueError('A previous target outcome is invalid. Reload this review.')
    return {'previousInstanceId': previous_id, 'statuses': statuses}


def legacy_target(sections, answers_by_field, *, decode):
    """Present old free-text MCM answers as one unchanged historical target."""
    values = {}
    for section in sections or []:
        for field in section.get('fields', []):
            title = (field.get('title') or '').strip().casefold()
            if title in {'next month focus', 'expected evidence next month'}:
                saved = answers_by_field.get(field.get('id'))
                answer = decode(saved.get('answer')) if saved else None
                values[title] = answer.strip() if isinstance(answer, str) else ''
    focus = values.get('next month focus', '')
    evidence = values.get('expected evidence next month', '')
    if not focus and not evidence:
        return []
    return [{'id': 'legacy-next-month', 'focus': focus, 'evidence': evidence, 'dueAt': None}]
