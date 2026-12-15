"""Convert UTC slot instants using Graph workingHours.timeZone, including custom rules.

Graph getSchedule returns either a named timeZoneBase or customTimeZone.
The latter's Exchange biases use UTC = local + bias (see the Pacific example):
https://learn.microsoft.com/graph/api/calendar-getschedule
No mailbox settings are changed and unknown rules never fall back to UK hours.
"""
from calendar import monthrange
from datetime import datetime, time, timedelta, timezone

from config.time_zones import calendar_zone


_WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError('Invalid Outlook time zone rule.')
    return value


def _transition(rule, year):
    # A recurring rule has year=0. Do not guess the meaning of other year rules.
    if rule['year'] != 0:
        raise ValueError('Unsupported Outlook time zone transition year.')
    month = _integer(rule['month'], 1, 12)
    occurrence = _integer(rule['dayOccurrence'], 1, 5)
    weekday = _WEEKDAYS.index(rule['dayOfWeek'].lower())
    first_weekday, last_day = monthrange(year, month)
    day = 1 + (weekday - first_weekday) % 7 + (occurrence - 1) * 7
    if day > last_day:  # Windows/Exchange occurrence 5 means the last weekday.
        day -= 7
    clock = time.fromisoformat(rule['time'])
    if clock.tzinfo is not None:
        raise ValueError('Outlook transition must be a local clock.')
    return datetime.combine(datetime(year, month, day), clock)


def working_time_converter(spec, day):
    """Return an instant-to-local-clock converter for the requested day's slots.

    Resolve transitions in UTC before converting each endpoint. This avoids
    guessing ambiguous autumn wall clocks or treating a DST day as 24 hours.
    """
    if spec.get('@odata.type', '').lstrip('#') != 'microsoft.graph.customTimeZone' and 'bias' not in spec:
        zone = calendar_zone(spec['name'])
        return lambda instant: instant.astimezone(zone)

    bias = _integer(spec['bias'], -1439, 1439)
    standard_zone = timezone(timedelta(minutes=-bias))
    standard, daylight = spec.get('standardOffset'), spec.get('daylightOffset')
    # No transition rules (or two disabled rules) describe a fixed offset.
    if standard is None and daylight is None:
        return lambda instant: instant.astimezone(standard_zone)
    if not isinstance(standard, dict) or not isinstance(daylight, dict):
        raise ValueError('Incomplete Outlook time zone transitions.')
    if standard.get('month') == 0 and daylight.get('month') == 0:
        return lambda instant: instant.astimezone(standard_zone)

    daylight_bias = _integer(daylight['daylightBias'], -1439, 1439)
    daylight_zone = timezone(timedelta(minutes=-_integer(bias + daylight_bias, -1439, 1439)))
    transitions = []
    # Include last year's last transition for southern-hemisphere January,
    # plus next year's for slots that cross a year boundary in the work zone.
    for year in range(day.year - 1, day.year + 2):
        into_daylight = _transition(daylight, year).replace(tzinfo=standard_zone).astimezone(timezone.utc)
        into_standard = _transition(standard, year).replace(tzinfo=daylight_zone).astimezone(timezone.utc)
        if into_daylight == into_standard:
            raise ValueError('Conflicting Outlook time zone transitions.')
        transitions.extend(((into_daylight, daylight_zone), (into_standard, standard_zone)))
    transitions.sort(key=lambda item: item[0])

    def convert(instant):
        if instant.tzinfo is None:
            raise ValueError('An Outlook slot must identify an instant.')
        for transition, zone in reversed(transitions):
            if instant >= transition:
                return instant.astimezone(zone)
        raise ValueError('Outlook slot is outside the requested transition window.')

    return convert
