"""Pure validation of the existing international public-ID contract.

For unambiguous records, retain sha256(country:year:source_key:label:1)[:24].
The date is deliberately absent; name/provider-ID changes create a different
public identity. It does not prove provider completeness.

Batch 3C.5 NEW canonical-ID contract (not a historical-ID inference):
namespace 28dd44a7-eb9a-5224-8b6e-31fa3675302e is fixed for this application
(UUID v5 of NAMESPACE_URL and urn:lms-v2:curriculum:calendar-holidays:v1).
Use UUID v5 of that namespace and the compact, ASCII-escaped JSON array
[source_kind, source_record_id]. Only genuinely new identities use this rule;
existing IDs, including archived matches, remain opaque and are retained.
The calendar owner ID remains COUNTRY:YEAR. Omission is not withdrawal proof.
"""
import hashlib
import json
from datetime import date, datetime
from uuid import UUID, uuid5


CANONICAL_NAMESPACE = UUID('28dd44a7-eb9a-5224-8b6e-31fa3675302e')


def canonical_holiday_id(source_kind, source_record_id):
    if not all(isinstance(value, str) and value for value in (source_kind, source_record_id)):
        raise InvalidHolidayResponse('Holiday identity is unavailable.')
    material = json.dumps([source_kind, source_record_id], ensure_ascii=True, separators=(',', ':'))
    return str(uuid5(CANONICAL_NAMESPACE, material))


def plan_country_holidays(holidays, existing, saved_holidays, *, country, calendar_id):
    """Choose exact IDs and reject uncertain omissions; never infer continuity."""
    if not isinstance(holidays, list) or not holidays:
        raise InvalidHolidayResponse('No public holidays returned; saved data was retained.')
    for rows in (holidays, saved_holidays):
        if not isinstance(rows, list) or any(not isinstance(item, dict) or not isinstance(item.get('id'), str)
                                             or not item['id'] for item in rows):
            raise InvalidHolidayResponse('Calendar identities are malformed; saved data was retained.')
    incoming = {item['id']: item for item in holidays}
    if len(incoming) != len(holidays):
        raise InvalidHolidayResponse('Holiday provider returned ambiguous identities.')
    sources = {(row['source_kind'], row['source_record_id']): row for row in existing}
    ids = {row['id']: row for row in existing}
    active = {row['source_record_id'] for row in existing
              if row['source_kind'] == 'country_official' and row['country_calendar_id'] == calendar_id
              and not row['is_archived']}
    active.update(item['id'] for item in saved_holidays)
    if active - incoming.keys():
        raise InvalidHolidayResponse('Holiday response omits existing identities without verified withdrawal evidence; saved data was retained.')
    planned = []
    for source_id, item in incoming.items():
        previous = sources.get(('country_official', source_id))
        if previous and (previous['country_code'] != country or previous['country_calendar_id'] != calendar_id):
            raise InvalidHolidayResponse('Holiday source ownership conflicts with this country calendar; saved data was retained.')
        canonical = previous['id'] if previous else canonical_holiday_id('country_official', source_id)
        collision = ids.get(canonical)
        if collision and (collision['source_kind'], collision['source_record_id']) != ('country_official', source_id):
            raise InvalidHolidayResponse('Canonical holiday identity conflicts with another source; saved data was retained.')
        planned.append({**item, 'canonical_id': canonical, 'existing': previous is not None})
    return planned


class InvalidHolidayResponse(ValueError):
    """A credential-free, user-safe provider validation error."""


def normalize_response(body, country, year):
    if not isinstance(body, dict) or not isinstance(body.get('meta'), dict) or body['meta'].get('code') != 200:
        raise InvalidHolidayResponse('Holiday provider returned an invalid calendar.')
    response = body.get('response')
    items = response.get('holidays') if isinstance(response, dict) else None
    if not isinstance(items, list) or not items or any(not isinstance(item, dict) for item in items):
        raise InvalidHolidayResponse('No public holidays returned for this country/year; verify plan coverage.')
    normalized = []
    identities = set()
    sources = set()
    for item in items:
        kinds = item.get('type')
        if not isinstance(kinds, list) or not kinds or any(not isinstance(kind, str) or not kind.strip() for kind in kinds):
            raise InvalidHolidayResponse('Holiday provider returned invalid holiday types.')
        context = item.get('country')
        if (not isinstance(context, dict) or not isinstance(context.get('id'), str)
                or context['id'].upper() != country.upper()):
            raise InvalidHolidayResponse('Holiday provider returned a different country context.')
        try:
            value = item['date']['iso']
            label = item['name']
            if not isinstance(value, str) or not isinstance(label, str) or not label.strip():
                raise ValueError()
            day = date.fromisoformat(value[:10])
            if len(value) != 10:
                datetime.fromisoformat(value.replace('Z', '+00:00'))
            if day.year != year:
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise InvalidHolidayResponse('Holiday provider returned an invalid dated entry.') from None
        if not {kind.lower() for kind in kinds}.intersection({'national holiday', 'public holiday', 'bank holiday', 'federal holiday'}):
            continue
        label = label.strip()
        source_key = item.get('urlid') or item.get('canonical_url') or label
        if not isinstance(source_key, str) or not source_key.strip():
            raise InvalidHolidayResponse('Holiday provider returned an invalid source identity.')
        # Occurrence numbers cannot prove continuity after reorder/date changes.
        # The provider reuses one urlid for a holiday and its substitute/observed
        # day ("Independence Day" + "Independence Day (substitute)"); the label is
        # already part of the identity, so the pair is the unit. A repeated pair
        # stays ambiguous and is rejected rather than silently numbered.
        if (source_key, label) in sources:
            raise InvalidHolidayResponse('Holiday provider returned duplicate or ambiguous identities; no calendar was replaced.')
        sources.add((source_key, label))
        identity = 'calendarific:' + hashlib.sha256(f'{country}:{year}:{source_key}:{label}:1'.encode()).hexdigest()[:24]
        if identity in identities:
            raise InvalidHolidayResponse('Holiday provider returned ambiguous identities.')
        identities.add(identity)
        normalized.append((value, item['name'], dict(id=identity, label=label, startDate=day.isoformat(), endDate=day.isoformat(),
                               source='calendarific', country=country, type='Public holiday')))
    if not normalized:
        raise InvalidHolidayResponse('No national public holidays returned; verify the provider coverage.')
    return [row for _, _, row in sorted(normalized, key=lambda item: item[:2])]
