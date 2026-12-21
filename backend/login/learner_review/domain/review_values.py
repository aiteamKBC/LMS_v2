"""Pure shaping for the Advanced Admin learner review: stored JSON, list order, saved-month exposure, review days, sign-off summaries and enrolment previews.

Moved from login/advanced_admin.py unchanged.
"""
import json


def _json_data(value):
    if isinstance(value, (bytes, bytearray, str)):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def _admin_marking_submission(row, serialize):
    """Expose the saved assignment month without returning the full private draft."""
    item = serialize(row)
    content = _json_data(row.get('full_submission'))
    monthly = content.get('monthlyAssignment') if isinstance(content, dict) else None
    month = monthly.get('month') if isinstance(monthly, dict) else None
    if isinstance(month, str) and len(month) == 7 and month[4] == '-' \
            and month[:4].isdigit() and month[5:].isdigit() and 1 <= int(month[5:]) <= 12:
        item['planMonth'] = month
    else:
        item['planMonth'] = None
    return item


def _learner_list_sort_key(profile, programme_code, initial_ids):
    """Keep the first approved learners first, then order new cohorts for review."""
    initial = str(profile.aptem_id) in initial_ids
    cohort = (profile.cohort or '').strip().casefold()
    priority = (
        0 if programme_code == 'ME' and cohort in ('feb 2026', 'february 2026') else
        1 if programme_code == 'PCP' and cohort in ('jun 2026', 'june 2026') else
        2 if programme_code == 'ME' and cohort in ('jun 2026', 'june 2026') else
        3
    )
    return (0 if initial else 1, 0 if initial else priority,
            profile.full_name.casefold(), profile.id)


def _preview_document(value):
    """Keep saved enrolment answers readable without embedding signature images."""
    if isinstance(value, dict):
        return {key: _preview_document(item) for key, item in value.items()
                if 'signature' not in key.casefold()}
    if isinstance(value, list):
        return [_preview_document(item) for item in value]
    if isinstance(value, str) and value.startswith('data:image/'):
        return '[Image on file]'
    return value


def _review_day(value):
    if value is None:
        return None
    if hasattr(value, 'date'):
        value = value.date()
    text = str(value)
    return text[:10] if len(text) >= 10 else None


def _review_signature_summary(family, requirements, signed):
    """Expose confirmed sign-off dates only, never signature images or inferred Aptem sign-offs."""
    defaults = {'advisor': True, 'participant': True, 'employer': family == 'pr'}
    rules = {**defaults, **(requirements or {})}
    result = {}
    for label, role in (('coach', 'advisor'), ('student', 'participant'), ('manager', 'employer')):
        signed_at = (signed or {}).get(role)
        result[label] = {
            'required': rules.get(role) is True,
            'signed': signed_at is not None if signed is not None else None,
            'signedAt': signed_at.isoformat() if signed_at else None,
        }
    return result
