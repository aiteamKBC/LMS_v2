"""Calendar reference and field-level inheritance. Plain values, no I/O."""

import hashlib
from datetime import date
from curriculum_api.catalogue.domain.holiday_identity import england_calendar_rows, holiday_row_source, resolve_holiday_identity

DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
FIELDS = ('calendar_country_code', 'observe_public_holidays', 'weekend_days_mode', 'weekend_days')


class CalendarReferenceUnavailable(ValueError):
    """Reference failure must not masquerade as an empty or GB calendar."""


def country_reference(rows):
    if not rows:
        raise CalendarReferenceUnavailable('The delivery calendar country reference is unavailable.')
    reference = {}
    for row in rows:
        code = row.get('country_code')
        days = row.get('default_weekend_days')
        if (not isinstance(code, str) or len(code) != 2 or not code.isascii()
                or not code.isalpha() or code != code.upper() or code in reference
                or not isinstance(row.get('country_name'), str) or not row['country_name'].strip()
                or not isinstance(row.get('is_supported'), bool)
                or not isinstance(days, (list, tuple)) or len(days) > 7
                or any(day not in DAYS for day in days) or len(set(days)) != len(days)):
            raise CalendarReferenceUnavailable('The delivery calendar country reference is invalid.')
        reference[code] = {**row, 'default_weekend_days': tuple(days)}
    return reference


def supported_country(code, reference):
    if not reference:
        raise CalendarReferenceUnavailable('The delivery calendar country reference is unavailable.')
    if not isinstance(code, str) or code not in reference or not reference[code]['is_supported']:
        raise ValueError('Choose a supported delivery calendar country.')
    return reference[code]


def stored_configuration(row):
    """Copy the four stored fields without materializing inherited values."""
    row = row or {}
    return {
        'calendar_country_code': row.get('calendar_country_code'),
        'observe_public_holidays': row.get('observe_public_holidays'),
        'weekend_days_mode': row.get('weekend_days_mode', 'inherit'),
        'weekend_days': list(row['weekend_days']) if isinstance(row.get('weekend_days'), (tuple, list)) else row.get('weekend_days', []),
    }


def effective_configuration(row, parent, reference):
    """Resolve one cohort/root or module/cohort pair; never mutate either row."""
    own = stored_configuration(row)
    inherited = stored_configuration(parent) if parent is not None else None
    parent_country = inherited['calendar_country_code'] if inherited is not None else None
    if parent_country is None:
        parent_country = 'GB'
    code = own['calendar_country_code'] if own['calendar_country_code'] is not None else parent_country
    country = supported_country(code, reference)
    observe = own['observe_public_holidays']
    if observe is None:
        observe = inherited['observe_public_holidays'] if inherited is not None else None
        if observe is None:
            observe = True
    if not isinstance(observe, bool):
        raise ValueError('Observe public holidays must be true or false.')
    mode = own['weekend_days_mode']
    if mode == 'override':
        days = own['weekend_days']
        if not isinstance(days, (list, tuple)) or len(days) > 7 or any(day not in DAYS for day in days):
            raise ValueError('Choose valid weekly rest days.')
    elif mode == 'inherit':
        changed_country = own['calendar_country_code'] is not None and code != parent_country
        if inherited is not None and not changed_country and inherited['weekend_days_mode'] not in ('inherit', 'override'):
            raise ValueError('Choose inherit or override for weekly rest days.')
        if inherited is not None and not changed_country and inherited['weekend_days_mode'] == 'override':
            days = inherited['weekend_days']
            if not isinstance(days, (list, tuple)) or len(days) > 7 or any(day not in DAYS for day in days):
                raise ValueError('Choose valid weekly rest days.')
        else:
            days = country['default_weekend_days']
    else:
        raise ValueError('Choose inherit or override for weekly rest days.')
    return {'country': code, 'observePublicHolidays': observe,
            'weekendDays': [day for day in DAYS if day in days]}


def has_explicit_configuration(row):
    own = stored_configuration(row)
    return (own['calendar_country_code'] is not None or own['observe_public_holidays'] is not None
            or own['weekend_days_mode'] == 'override')


def policy_column_update(value, stored, reference, *, effective=None):
    """Map only supplied policy fields. Special closures/selections have other owners."""
    if value is None:
        return dict(zip(FIELDS, (None, None, 'inherit', [])))
    if not isinstance(value, dict):
        raise ValueError('Calendar settings must be an object, or null to inherit.')
    for field, limit in (('manualHolidays', 366), ('excludedHolidayIds', 2000)):
        if field in value and (not isinstance(value[field], list) or len(value[field]) > limit):
            raise ValueError('Invalid calendar holiday list.')
    if value.get('manualHolidays'):
        raise ValueError('Saving private calendar closures is unavailable until their storage is approved.')
    if value.get('excludedHolidayIds'):
        raise ValueError('Saving calendar policy holiday exclusions is unavailable in this batch.')
    update = {}
    if 'country' in value:
        code = value['country']
        if code is not None:
            code = str(code).upper()
            supported_country(code, reference)
        update['calendar_country_code'] = code
    if 'observePublicHolidays' in value:
        observe = value['observePublicHolidays']
        if observe is not None and not isinstance(observe, bool):
            raise ValueError('Observe public holidays must be true or false.')
        update['observe_public_holidays'] = observe
    if 'weekendDays' in value:
        days = value['weekendDays']
        if days is None:
            update.update(weekend_days_mode='inherit', weekend_days=[])
        else:
            if not isinstance(days, list) or len(days) > 7 or any(day not in DAYS for day in days):
                raise ValueError('Choose valid weekly rest days.')
            update.update(weekend_days_mode='override', weekend_days=[day for day in DAYS if day in days])
    if stored and effective is not None:
        # A full compatibility DTO may contain inherited display values. An
        # unchanged round trip must not turn those into stored overrides.
        for api, column in (('country', 'calendar_country_code'), ('observePublicHolidays', 'observe_public_holidays')):
            if stored.get(column) is None and value.get(api) == effective[api]:
                update.pop(column, None)
        same_country = 'country' not in value or value['country'] == effective['country']
        if stored.get('weekend_days_mode') == 'inherit' and same_country and value.get('weekendDays') == effective['weekendDays']:
            update.pop('weekend_days_mode', None)
            update.pop('weekend_days', None)
    return update


def normalise_compatibility_policy(value, reference):
    """None inherits; an empty list explicitly permits all seven weekdays."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('Calendar settings must be an object, or null to inherit.')
    country = str(value.get('country', 'GB')).upper()
    preset = supported_country(country, reference)
    weekend = value.get('weekendDays', list(preset['default_weekend_days']))
    if not isinstance(weekend, list) or any(day not in DAYS for day in weekend):
        raise ValueError('Choose valid weekly rest days.')
    public = value.get('observePublicHolidays', True)
    if not isinstance(public, bool):
        raise ValueError('Observe public holidays must be true or false.')
    excluded = value.get('excludedHolidayIds', [])
    if not isinstance(excluded, list) or len(excluded) > 2000:
        raise ValueError('Invalid holiday exclusions.')
    manual = value.get('manualHolidays', [])
    if not isinstance(manual, list) or len(manual) > 366:
        raise ValueError('Invalid manual closure list.')
    cleaned = []
    for item in manual:
        if not isinstance(item, dict):
            raise ValueError('Each manual closure needs a name and dates.')
        label = str(item.get('label', '')).strip()
        try:
            start = date.fromisoformat(str(item.get('startDate', '')))
            end = date.fromisoformat(str(item.get('endDate') or start.isoformat()))
        except ValueError as exc:
            raise ValueError('Manual closures need valid dates.') from exc
        if not label or len(label) > 200 or end < start or (end - start).days > 730:
            raise ValueError('Check the manual closure name and date range.')
        identity = str(item.get('id') or hashlib.sha256(f'{label}:{start}:{end}'.encode()).hexdigest()[:24])
        if not identity.startswith('manual:'):
            identity = 'manual:' + identity
        cleaned.append(dict(id=identity, label=label, startDate=start.isoformat(), endDate=end.isoformat(), source='authored'))
    return dict(country=country, weekendDays=[day for day in DAYS if day in weekend],
                observePublicHolidays=public, excludedHolidayIds=list(dict.fromkeys(str(x) for x in excluded)),
                manualHolidays=cleaned)



def apply_holiday_choices(policy, holidays):
    """Only official dates in the effective country can close delivery."""
    country = policy.get('country', 'GB') if policy else 'GB'
    rows = england_calendar_rows(holidays) if country == 'GB' else [
        item for item in holidays or [] if isinstance(item, dict) and holiday_row_source(item) == 'calendarific'
        and (item.get('country_code') or item.get('country')) == country]
    if policy is None:
        return rows
    if not policy['observePublicHolidays']:
        return []
    excluded = set(policy.get('excludedHolidayIds', []))
    for identifier in excluded:
        resolve_holiday_identity(identifier, holidays or [])
    return [item for item in rows if str(item.get('id')) not in excluded]


def non_delivery_reason(day, policy, holidays):
    """Custom policy only. The caller retains the original England function."""
    if DAYS[day.weekday()] in policy['weekendDays']:
        return f'{DAYS[day.weekday()]} is a weekly rest day for this delivery calendar.'
    for item in holidays:
        if str(item.get('startDate', '')) <= day.isoformat() <= str(item.get('endDate') or item.get('startDate', '')):
            kind = 'Manual closure' if item.get('source') == 'authored' else 'Public holiday'
            return f"{kind}: {item.get('label') or 'non-delivery date'}."
    return ''
