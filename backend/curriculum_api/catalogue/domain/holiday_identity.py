"""Pure holiday source ownership and identity; no calendar planning or I/O."""

from curriculum_api.catalogue.domain.read_contracts import HOLIDAY_SOURCE_AUTHORED as _default_HOLIDAY_SOURCE_AUTHORED
from curriculum_api.catalogue.domain.read_contracts import HOLIDAY_SOURCE_GOVUK as _default_HOLIDAY_SOURCE_GOVUK
from curriculum_api.catalogue.domain.values import clean_str as _default_clean_str


class AmbiguousHolidayIdentity(ValueError):
    """A public identifier names more than one canonical holiday."""


def resolve_holiday_identity(identifier, rows):
    """Accept an unambiguous public or canonical id; never guess precedence."""
    identifier = str(identifier or '').strip()
    matches = {}
    ambiguous = False
    for row in rows:
        row = row or {}
        canonical = str(row.get('calendar_holiday_id') or row.get('id') or '')
        if identifier and identifier == str(row.get('id') or '') and row.get('_ambiguous_public_id'):
            ambiguous = True
        if identifier and identifier in {canonical, str(row.get('id') or '')}:
            # Preview/serialized calendars retain source ownership, but do not
            # publish the database PK. Equal public ids from different sources
            # must not collapse into one match after serialization.
            key = ('canonical', canonical) if row.get('calendar_holiday_id') else (
                'public', canonical, holiday_row_source(row),
                str(row.get('country_code') or row.get('country') or '').upper(),
            )
            matches[key] = row
    if ambiguous or len(matches) > 1:
        raise AmbiguousHolidayIdentity('Holiday identifier matches multiple sources. No changes were saved.')
    return next(iter(matches.values()), None)


def england_calendar_rows(rows):
    """Official England dates only; retain authored records outside planning."""
    result = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        source = holiday_row_source(row)
        country = str(row.get('country_code') or row.get('country') or '').strip().upper()
        if (source == _default_HOLIDAY_SOURCE_GOVUK and country in {'', 'GB'}
                and row.get('division') in (None, '', 'england-and-wales')):
            result.append(row)
    return result


def holiday_row_source(
    row,
    *,
    clean_str=_default_clean_str,
    HOLIDAY_SOURCE_GOVUK=_default_HOLIDAY_SOURCE_GOVUK,
    HOLIDAY_SOURCE_AUTHORED=_default_HOLIDAY_SOURCE_AUTHORED,
):
    """Public source classification, with normalized ownership authoritative.

    ``division`` and ``holiday_date`` are columns only the GOV.UK mirror has, so
    they identify a bank holiday without the caller having to say. An already
    serialized row states its own source and is believed.
    """
    row = row or {}
    kind = row.get('source_kind')
    if kind is not None:
        return {
            'local': HOLIDAY_SOURCE_AUTHORED,
            'england_official': HOLIDAY_SOURCE_GOVUK,
            'country_official': 'calendarific',
        }[kind]
    stated = clean_str(row.get('source')).lower()
    if stated in {HOLIDAY_SOURCE_GOVUK, HOLIDAY_SOURCE_AUTHORED, 'calendarific'}:
        return stated
    if row.get('division') or row.get('holiday_date'):
        return HOLIDAY_SOURCE_GOVUK
    return HOLIDAY_SOURCE_AUTHORED
