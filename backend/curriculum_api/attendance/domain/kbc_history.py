"""Interpret saved KBC attendance values; no storage or HTTP dependencies."""
import re

RECENT_LECTURE_LIMIT = 4


def _session_number(lecture_name):
    match = re.search(r'\b(?:lecture|lec|session|l)\s*#?\s*(\d+)\b', lecture_name or '', re.I)
    return int(match.group(1)) if match else None


def _attendance_status(value, source_status):
    if str(source_status or '').strip().lower() == 'absent':
        return 'absent'
    if value == 1:
        return 'present'
    if value == 0:
        return 'absent'
    return None


def _session_date(value):
    """Return the KBC calendar day for date and timestamp-shaped values."""
    return str(value or '').strip()[:10]
