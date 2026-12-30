"""Where the GOV.UK bank holiday feed is read from, where its mirror and check ledger
live, and how often the background refresh asks whether a check is due.
"""

from __future__ import annotations

import os

#: The feed behind https://www.gov.uk/bank-holidays.
BANK_HOLIDAYS_URL = 'https://www.gov.uk/bank-holidays.json'
#: England and Wales share a single set of bank holidays; this is their key in
#: the feed, and the value stored in the table's ``division`` column.
DIVISION = 'england-and-wales'

HOLIDAYS_TABLE = 'england_holidays'
SYNCS_TABLE = 'england_holiday_syncs'

FEED_TIMEOUT_SECONDS = float(os.environ.get('ENGLAND_HOLIDAY_FEED_TIMEOUT', '30'))

#: The background refresh, off only where a background thread reading the
#: database is a problem -- the test runner sets this to 0, exactly as it does
#: for cache warming.
AUTO_SYNC_ENABLED = os.environ.get('ENGLAND_HOLIDAY_AUTO_SYNC', 'true').lower() not in {'false', '0', 'no'}
#: How long a successful check stays good for. GOV.UK changes this feed a
#: handful of times a decade, so a day is already far more often than the data
#: moves; the point of the interval is to bound how long a change can sit
#: unnoticed, not to keep up with a fast source.
AUTO_SYNC_INTERVAL_HOURS = float(os.environ.get('ENGLAND_HOLIDAY_SYNC_INTERVAL_HOURS', '24'))
#: After a failed check, how long before trying again. Short enough that a
#: half-hour GOV.UK outage does not cost a day of currency, long enough that a
#: sustained one is not retried on every page load.
AUTO_SYNC_RETRY_MINUTES = float(os.environ.get('ENGLAND_HOLIDAY_SYNC_RETRY_MINUTES', '30'))


class FeedUnavailable(RuntimeError):
    """GOV.UK could not be read, or answered with something unusable."""
