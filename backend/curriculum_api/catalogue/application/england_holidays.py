"""Keeping England's bank holidays current, and saying what moved.

``curriculum.england_holidays`` is a mirror of the feed GOV.UK publishes at
https://www.gov.uk/bank-holidays.json. A mirror is only worth having if it is
current: every cohort takes the bank holidays inside its own dates, and every
module session plan steps over them, so a holiday GOV.UK moves and we do not is
a session planned onto a day the country is closed.

This module is the one place that check lives. Three callers share it:

``run_sync(source='command')``
    ``python manage.py fetch_england_holidays``, run by hand or from cron.
``run_sync(source='manual')``
    The "Check GOV.UK now" button on the England Holidays page.
``auto_sync_if_due()``
    The background refresh. Any read of the holiday calendar asks whether a
    check is due, and if it is, one runs on a thread behind the response. That
    is what makes the mirror self-maintaining on a deployment with no cron and
    no worker: the first page load after the interval expires does the check.

Every check is recorded in ``curriculum.england_holiday_syncs``, including the
ones that found nothing and the ones that could not reach GOV.UK. That ledger is
the answer to "which holidays changed on the website?" -- the question the page
puts in front of a curriculum designer, who otherwise has no way to know that a
date under their cohorts moved.

On the current curriculum database the mirror is ``calendar_holidays``
(``source_kind = 'england_official'``, see ``calendar_holidays``) and there is
no check ledger: the history list is empty, and "last checked" is the newest
``fetched_at`` on the mirrored dates.

What counts as a change
-----------------------
The feed is keyed by date within a division, and so is the table. So:

* a date the feed carries and we do not is **added**;
* a date we both carry whose title, note or bunting flag differs is **changed**;
* a date we carry that the feed no longer lists, *inside the span the feed
  covers*, is **withdrawn** -- GOV.UK took it back, and it is deleted here too,
  because a holiday that is not a holiday any more must stop closing sessions;
* a date we carry from *before* the feed's span has simply aged out of GOV.UK's
  rolling ten-year window. It is kept: it is still the date a past cohort was
  scheduled around, and forgetting it would silently rewrite that history.

A holiday that *moves* -- Boxing Day sliding to the 28th because the 26th fell on
a Saturday -- arrives as a withdrawal and an addition, since the date is the key.
``pair_moves`` puts those two back together so the report can say "Boxing Day:
26 Dec -> 28 Dec" instead of listing an unexplained removal next to an
unexplained arrival.

The code now lives in ``curriculum_api/holiday_feed/`` (feed settings and change
planning in domain, the GOV.UK read, the mirror and the check ledger in
infrastructure, one check and the background refresh in application). This module
re-exports it, and ``forward_attribute_writes`` keeps it the one patch point: a
test that replaces ``run_sync`` or ``AUTO_SYNC_ENABLED`` here still reaches the
code that uses it. The in-process refresh schedule (``_AUTO_SYNC_RUNNING``,
``_AUTO_SYNC_NEXT_PROBE``) lives only in ``holiday_feed.application.auto_refresh``.
"""

from __future__ import annotations

import json  # noqa: F401 - compatibility exports
import logging
import os  # noqa: F401 - compatibility exports
import threading  # noqa: F401 - compatibility exports
import uuid  # noqa: F401 - compatibility exports
from datetime import datetime, timedelta, timezone  # noqa: F401 - compatibility exports

import requests  # noqa: F401 - compatibility exports
from django.db import connection, connections, transaction  # noqa: F401 - compatibility exports

from curriculum_api.catalogue.domain import values as catalogue_values  # noqa: F401 - compatibility exports
from curriculum_api.catalogue.infrastructure import database_reads  # noqa: F401 - compatibility exports
from curriculum_api import calendar_holidays  # noqa: F401 - compatibility exports
from curriculum_api.catalogue.domain import hierarchy_dates  # noqa: F401 - compatibility exports

from curriculum_api.holiday_feed.domain.feed_settings import (  # noqa: F401 - compatibility exports
    AUTO_SYNC_ENABLED,
    AUTO_SYNC_INTERVAL_HOURS,
    AUTO_SYNC_RETRY_MINUTES,
    BANK_HOLIDAYS_URL,
    DIVISION,
    FEED_TIMEOUT_SECONDS,
    HOLIDAYS_TABLE,
    SYNCS_TABLE,
    FeedUnavailable,
)
from curriculum_api.holiday_feed.domain.feed_changes import (  # noqa: F401 - compatibility exports
    as_datetime,
    change_count,
    pair_moves,
    plan_changes,
)
from curriculum_api.holiday_feed.infrastructure.govuk_feed import read_feed  # noqa: F401 - compatibility exports
from curriculum_api.holiday_feed.infrastructure.holiday_mirror import apply_changes, stored_holidays  # noqa: F401 - compatibility exports
from curriculum_api.holiday_feed.infrastructure.sync_ledger import (  # noqa: F401 - compatibility exports
    last_check,
    last_successful_check,
    provision_sync_table,
    recent_syncs,
    record_sync,
    serialize_sync_row,
)
from curriculum_api.holiday_feed.application.feed_sync import run_sync  # noqa: F401 - compatibility exports
from curriculum_api.holiday_feed.application.auto_refresh import (  # noqa: F401 - compatibility exports
    _AUTO_SYNC_LOCK,
    _auto_sync_worker,
    auto_sync_if_due,
    reset_auto_sync_state,
    sync_status,
)

logger = logging.getLogger(__name__)

from curriculum_api.holiday_feed.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("holiday_feed",))
