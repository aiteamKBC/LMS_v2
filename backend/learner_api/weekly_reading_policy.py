"""Weekly page-time credit policy; observations remain separate from credit."""
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo

from django.db import connections
from old_otjh.service import ServiceError
from .activity_requirements import has_required_hours
from .working_rules import parse_declared_completion, working_rule_failure

MAX_SECONDS = 15 * 60
UK = ZoneInfo('Europe/London')


def completed_required(payload):
    return any(row.get('status') == 'completed' and has_required_hours(row.get('expectedHours'))
               for row in (payload.get('selectedWeek') or {}).get('activities', []))


def completed_required_activities(payload):
    return {str(row['id']): row for row in (payload.get('selectedWeek') or {}).get('activities', [])
            if row.get('status') == 'completed' and has_required_hours(row.get('expectedHours'))}


def module_holidays(module_id):
    # Use the same cohort-selected bank holidays as activity completion.
    from curriculum_api.views import HOLIDAY_SOURCE_GOVUK, cohort_selected_holidays_by_cohort, holiday_details_by_date
    with connections['enrolment'].cursor() as cursor:
        cursor.execute('SELECT cohort_id FROM curriculum.modules WHERE module_catalogue_id=%s LIMIT 1', [module_id])
        row = cursor.fetchone()
    if not row or not row[0]:
        return {}
    cohort = str(row[0])
    return holiday_details_by_date([item for item in cohort_selected_holidays_by_cohort([cohort]).get(cohort, [])
                                   if item.get('source') == HOLIDAY_SOURCE_GOVUK])


def date_status(context, now, declared=None, *, holidays=None):
    holidays = module_holidays(context['moduleId']) if holidays is None else holidays
    chosen = parse_declared_completion(declared)
    failure = working_rule_failure(chosen or now, holiday_details=holidays)
    # Page-time change concerns closed dates; retain existing hours-of-day
    # behavior instead of adding an unrelated 08:00-17:00 restriction.
    if failure and failure['reason'] == 'outside_working_hours':
        failure = None
    if chosen and chosen > now:
        failure = dict(reason='outside_working_hours', holidayName='', message='The recording date and time cannot be in the future.')
    ranges = [dict(start=day.isoformat(), end=day.isoformat(), label=next((item.get('label', '') for item in items), ''))
              for day, items in sorted(holidays.items())]
    return {'recordingDay': now.astimezone(UK).date().isoformat(), 'dateRequired': bool(failure),
            'validation': failure, 'holidays': ranges,
            'declaredAt': chosen.isoformat() if chosen else None}


def require_recording_date(context, now, *, holidays=None):
    status = date_status(context, now, context.get('declaredAt'), holidays=holidays)
    if context.get('recordingDay', status['recordingDay']) != status['recordingDay']:
        status['dateRequired'] = True
        status['validation'] = dict(reason='outside_working_hours', holidayName='', message='A new study day has started. Review the recording date again.')
    if status['dateRequired']:
        raise ServiceError(status['validation']['message'] + ' Change the recording date or page time will not be counted.',
                           'reading_date_required', 409)
    return status


def capped_sessions(rows, draft, session_id, spans, context):
    """Merge verified cumulative receipts with a single 900s budget across months.

    Caller holds the learner timing/identity locks. Drafts contain verified
    evidence only, never accepted hours; another device can later release them.
    Existing credited hours are never reduced or rewritten to enforce the cap.
    """
    from .weekly_reading import monthly_intervals
    from .timing_ownership import merged
    months = deepcopy(draft)
    credited = {}
    for row in rows:
        month = row['reporting_month']
        if month in credited:
            raise ServiceError('Reading identity needs review.', 'identity_review_required', 409)
        credited[month] = row['actual_seconds'] or 0
        for sid, receipt in row['source_payload'].get('sessions', {}).items():
            bucket = months.setdefault(month, {})
            if bucket.get(sid, {}).get('milliseconds', -1) < receipt['milliseconds']:
                bucket[sid] = deepcopy(receipt)
    used = sum(max(credited.get(month, 0) * 1000, sum(r['milliseconds'] for r in receipts.values()))
               for month, receipts in months.items())
    used += sum(seconds * 1000 for month, seconds in credited.items() if month not in months)
    declared = context.get('declaredAt')
    intervals = ({datetime.fromisoformat(declared).astimezone(UK).strftime('%Y-%m'): spans}
                 if declared and spans else monthly_intervals(spans))
    for month, items in sorted(intervals.items()):
        items = merged(items)
        if not items:
            continue
        bucket = months.setdefault(month, {})
        prior = bucket.get(session_id, {}).get('milliseconds', 0)
        observed = sum(b-a for a, b in items)
        added = min(max(0, observed-prior), max(0, MAX_SECONDS*1000-used))
        if added:
            bucket[session_id] = dict(milliseconds=prior+added, start=items[0][0], end=items[-1][1],
                                      **({'declaredAt': declared} if declared else {}))
            used += added
    return months


def observed_seconds(months):
    return min(MAX_SECONDS, sum(sum(r['milliseconds'] for r in receipts.values()) // 1000 for receipts in months.values()))
