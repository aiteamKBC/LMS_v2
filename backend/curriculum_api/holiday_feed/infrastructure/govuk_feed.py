"""Reading the England and Wales bank holidays GOV.UK is publishing right now."""

from __future__ import annotations

import requests

from curriculum_api.catalogue.domain import values as catalogue_values
from curriculum_api.holiday_feed.domain.feed_settings import (
    BANK_HOLIDAYS_URL,
    DIVISION,
    FEED_TIMEOUT_SECONDS,
    FeedUnavailable,
)


def read_feed(url=BANK_HOLIDAYS_URL, timeout=FEED_TIMEOUT_SECONDS):
    """The England and Wales bank holidays GOV.UK is publishing right now.

    Returns ``{'YYYY-MM-DD': {...}}`` -- keyed by date, because that is the key
    the feed itself is unique on and the key the table is unique on.

    Raises ``FeedUnavailable`` rather than returning an empty result for any
    failure. An empty answer here would look exactly like "GOV.UK has abolished
    every bank holiday", and the withdrawal rule below would act on it.
    """
    try:
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise FeedUnavailable(f'Could not read {url}: {exc}') from exc

    events = (payload.get(DIVISION) or {}).get('events') or []
    if not events:
        raise FeedUnavailable(f'{url} returned no {DIVISION} holidays.')

    incoming = {}
    for event in events:
        holiday_date = catalogue_values.format_date(event.get('date'))
        title = catalogue_values.clean_str(event.get('title'))
        if not holiday_date or not title:
            continue
        incoming[holiday_date] = {
            'id': f'{DIVISION}:{holiday_date}',
            'title': title,
            'date': holiday_date,
            'notes': catalogue_values.clean_str(event.get('notes')),
            'bunting': bool(event.get('bunting')),
        }

    if not incoming:
        raise FeedUnavailable(
            f'{url} returned {len(events)} {DIVISION} events, none of them with '
            'both a date and a title.'
        )
    return incoming
