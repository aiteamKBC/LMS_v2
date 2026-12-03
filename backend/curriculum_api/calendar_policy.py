"""Delivery calendar choices. No I/O and no changes to legacy England rules."""
import json

DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
COUNTRIES = (
    ('GB', 'England (existing default)', ('Saturday', 'Sunday')),
)


def read_policy(row):
    row = row or {}
    value = row.get('calendarPolicy') if 'calendarPolicy' in row else row.get('calendar_policy')
    if isinstance(value, str):
        value = json.loads(value) if value else None
    return normalise_policy(value)


def normalise_policy(value):
    """None inherits; an empty list explicitly permits all seven weekdays."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('Calendar settings must be an object, or null to inherit.')
    country = str(value.get('country', 'GB')).upper()
    preset = next((item for item in COUNTRIES if item[0] == country), None)
    if not preset:
        raise ValueError('Only England is supported. Choose the England delivery calendar.')
    weekend = value.get('weekendDays', list(preset[2]))
    if not isinstance(weekend, list) or any(day not in DAYS for day in weekend):
        raise ValueError('Choose valid weekly rest days.')
    public = value.get('observePublicHolidays', True)
    if not isinstance(public, bool):
        raise ValueError('Observe public holidays must be true or false.')
    excluded = value.get('excludedHolidayIds', [])
    if not isinstance(excluded, list) or len(excluded) > 2000:
        raise ValueError('Invalid holiday exclusions.')
    manual = value.get('manualHolidays', [])
    if manual:
        raise ValueError('Only official England bank holidays are supported. Manual holidays cannot be added.')
    if not isinstance(manual, list) or len(manual) > 366:
        raise ValueError('Invalid manual closure list.')
    return dict(country=country, weekendDays=[day for day in DAYS if day in weekend],
                observePublicHolidays=public, excludedHolidayIds=list(dict.fromkeys(str(x) for x in excluded)),
                manualHolidays=[])


def merge_policy(payload, stored=None):
    """Omitted keeps the saved policy; explicit null restores inheritance."""
    if 'calendarPolicy' in payload or 'calendar_policy' in payload:
        return read_policy(payload)
    return read_policy(stored)


def apply_holiday_choices(policy, holidays):
    """Only the official England calendar can supply holiday dates."""
    holidays = england_holiday_rows(holidays)
    if policy is None:
        return holidays
    excluded = set(policy['excludedHolidayIds'])
    return [item for item in holidays
            if str(item.get('id')) not in excluded and policy['observePublicHolidays']]


def england_holiday_rows(holidays):
    """Recognize official rows in raw, serialized and legacy slot projections."""
    return [item for item in (holidays or []) if isinstance(item, dict)
            and item.get('source') in (None, '', 'gov.uk')
            and item.get('country') in (None, '', 'GB')
            and item.get('division') in (None, '', 'england-and-wales')
            and (item.get('source') == 'gov.uk'
                 or str(item.get('id') or '').startswith('england-and-wales:')
                 or item.get('holiday_date'))]


def non_delivery_reason(day, policy, holidays):
    """Custom policy only. The caller retains the original England function."""
    if DAYS[day.weekday()] in policy['weekendDays']:
        return f'{DAYS[day.weekday()]} is a weekly rest day for this delivery calendar.'
    for item in holidays:
        if str(item.get('startDate', '')) <= day.isoformat() <= str(item.get('endDate') or item.get('startDate', '')):
            kind = 'Manual closure' if item.get('source') == 'authored' else 'Public holiday'
            return f"{kind}: {item.get('label') or 'non-delivery date'}."
    return ''
