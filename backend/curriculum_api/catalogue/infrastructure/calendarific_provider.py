"""One mocked-in-tests transport request; never logs URLs or credentials."""
import os
import requests

from ..domain.international_holidays import InvalidHolidayResponse, normalize_response
from .country_calendar_reads import CalendarUnavailable


def fetch_holidays(country, year, *, require_complete=False):
    # Annual import/refresh uses the conservative no-omission sync policy.
    # This opt-in stronger assertion still has no provider evidence behind it.
    if require_complete:
        raise CalendarUnavailable('Country calendar synchronization is blocked pending verified provider completeness, '
                                  'saved data was retained.')
    key = os.environ.get('CALENDARIFIC_API_KEY', '').strip()
    if not key:
        raise CalendarUnavailable('Calendarific is not configured on the server.')
    try:
        response = requests.get('https://calendarific.com/api/v2/holidays',
                                params=dict(api_key=key, country=country, year=year, type='national'), timeout=20)
        if response.status_code != 200:
            raise CalendarUnavailable(f'Holiday provider returned HTTP {response.status_code}; no calendar was replaced.')
        body = response.json()
    except CalendarUnavailable:
        raise
    except (requests.RequestException, ValueError):
        raise CalendarUnavailable('Could not load public holidays; retry the sync.') from None
    try:
        return normalize_response(body, country, year)
    except InvalidHolidayResponse as exc:
        raise CalendarUnavailable(str(exc)) from None
