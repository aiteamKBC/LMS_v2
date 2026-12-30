"""Private no-store JSON responses and the validated date range, time zone, page and
learner of a recordings request.
"""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from django.http import JsonResponse


def _response(data, status=200):
    response = JsonResponse(data, status=status)
    response['Cache-Control'] = 'private, no-store'
    return response


def _parameters(params):
    start_day, end_day = date.fromisoformat(params.get('start', '')), date.fromisoformat(params.get('end', ''))
    if not 0 <= (end_day - start_day).days <= 30:
        raise ValueError()
    zone_name = params.get('timeZone', 'Europe/London')
    zone = ZoneInfo(zone_name)
    start = datetime.combine(start_day, time.min, zone).astimezone(timezone.utc)
    end = datetime.combine(end_day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
    offset, limit = int(params.get('offset', 0)), int(params.get('limit', 5))
    if offset < 0 or not 1 <= limit <= 10:
        raise ValueError()
    learner_id = params.get('learnerId', '')
    if learner_id and (not learner_id.isdecimal() or int(learner_id) <= 0):
        raise ValueError()
    return start, end, zone_name, offset, limit, str(int(learner_id)) if learner_id else ''
