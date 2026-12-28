"""Approved duration/timeframe rules. No AI inference or writes to meetings."""
from datetime import date, datetime
import math
from zoneinfo import ZoneInfo

from .hub_assessment import AssessmentUnavailable
from .hub_definitions import evaluation_rules

UK = ZoneInfo('Europe/London')


def covered_seconds(intervals):
    """Union verified actual intervals; do not sum overlapping transcript parts.

    The caller must supply intervals already attributed to this exact session.
    Naive/invalid instants are unavailable, never interpreted in machine time.
    """
    if not intervals:
        return None
    parsed = []
    for start, end in intervals:
        if (not isinstance(start, datetime) or not isinstance(end, datetime)
                or start.utcoffset() is None or end.utcoffset() is None
                or end.timestamp() <= start.timestamp()):
            raise AssessmentUnavailable('Verified actual duration intervals are unavailable.')
        parsed.append((start.timestamp(), end.timestamp()))
    parsed.sort()
    start, end = parsed[0]
    total = 0.0
    for next_start, next_end in parsed[1:]:
        if next_start <= end:
            end = max(end, next_end)
        else:
            total += end - start
            start, end = next_start, next_end
    return total + end - start


def duration_result(kind, seconds, evidence_ids):
    if kind not in ('PR', 'MCM'):
        raise AssessmentUnavailable('Choose the correct session form.')
    if seconds is not None and (type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds < 0):
        raise AssessmentUnavailable('Actual duration must be verified, finite and nonnegative.')
    rules, version = evaluation_rules()
    section = rules['progress_review' if kind == 'PR' else 'monthly_coaching']
    thresholds = section['duration_thresholds_minutes']
    minutes = seconds / 60 if seconds is not None else None
    selected = next((rule for rule in thresholds if minutes is not None and 'at_least' in rule and minutes >= rule['at_least']), thresholds[-1])
    limitations = [] if seconds is not None else ['Actual duration is not established by the supplied sources; this does not prove coach failure.']
    return {'score': selected['score'], 'rag': selected['rag'].lower(), 'status': selected['result'],
            'explanation': f'Verified actual duration: {minutes:g} minutes.' if minutes is not None else limitations[0],
            'evidenceIds': [] if kind == 'MCM' and selected['score'] == 1 else list(evidence_ids),
            'limitations': limitations, 'durationSeconds': seconds, 'rulesVersion': version}


def _uk_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise AssessmentUnavailable('Review instants must include their timezone.')
        return value.astimezone(UK).date()
    if isinstance(value, date):
        return value
    raise AssessmentUnavailable('Planned and actual dates must come from authoritative date fields.')


def timeframe_result(planned, actual, evidence_ids):
    rules, version = evaluation_rules()
    timeframe = rules['progress_review']['timeframe_rule']
    planned, actual = _uk_date(planned), _uk_date(actual)
    difference = abs((actual - planned).days) if planned and actual else None
    score = (timeframe['within_7_days'] if difference is not None and difference <= 7 else
             timeframe['within_14_days'] if difference is not None and difference <= 14 else
             timeframe['over_14_days_or_missing'])
    selected = next(row for row in rules['progress_review']['qualitative_scale'] if row['score'] == score)
    explanation = f'Actual review differs from the planned review date by {difference} UK calendar days.' if difference is not None else 'The planned or actual review date is not established by the supplied sources.'
    return {'score': score, 'rag': selected['rag'].lower(), 'status': selected['result'],
            'explanation': explanation, 'evidenceIds': list(evidence_ids), 'rulesVersion': version,
            'limitations': [] if difference is not None else [explanation], 'calendarDaysDifference': difference}
