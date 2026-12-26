"""Pure row values: explicit KSB codes, positive hours, stable LMS projection ids and the LMS 'marked' condition."""
import hashlib
import json
import re


def _has_hours(value):
    try:
        return float(value or 0) > 0
    except (TypeError, ValueError):
        return False


def _lms_row_id(learner_id, group_id, activity_id):
    """Stable id for a read-only LMS projection row.

    These rows are deliberately not inserted into the manual journal.  The
    id only needs to remain stable between reads so the activity expansion and
    signature digest do not jump when another source row is added.
    """
    ref = f'lms-journal:{learner_id}:{group_id}:{activity_id}'
    return int(hashlib.sha256(ref.encode()).hexdigest()[:13], 16)


def _lms_marked_where(alias='r'):
    """A learner has marked an activity when LMS progress is present."""
    prefix = f'{alias}.'
    return f"""(
        lower(coalesce({prefix}status, '')) NOT IN ('', 'not_started')
        OR coalesce({prefix}video_started, false)
        OR coalesce({prefix}video_completed, false)
        OR coalesce({prefix}reading_viewed, false)
        OR coalesce({prefix}quiz_attempted, false)
        OR coalesce({prefix}quiz_passed, false)
    )"""


def ksb_codes(value):
    """Only explicit codes in the source mapping; never infer from titles."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = [value]
    if isinstance(value, dict):
        value = [item for key in ('K', 'S', 'B')
                 if isinstance(value.get(key), list) for item in value[key]]
    if not isinstance(value, list):
        return []
    codes = []
    for item in value:
        code = str(item.get('code', '') if isinstance(item, dict) else item).strip().upper()
        if re.fullmatch(r'[KSB][0-9]+(?:\.[0-9]+)?', code) and code not in codes:
            codes.append(code)
    return codes
