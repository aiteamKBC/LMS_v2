"""One check of GOV.UK: read the feed, work out what moved, optionally write it, and
record the check.
"""

from __future__ import annotations

from datetime import datetime

from curriculum_api import calendar_holidays
from curriculum_api.catalogue.domain import values as catalogue_values
from curriculum_api.catalogue.infrastructure import database_reads
from curriculum_api.holiday_feed.domain.feed_changes import (
    change_count,
    pair_moves,
    plan_changes,
)
from curriculum_api.holiday_feed.domain.feed_settings import (
    BANK_HOLIDAYS_URL,
    HOLIDAYS_TABLE,
    FeedUnavailable,
)
from curriculum_api.holiday_feed.infrastructure.govuk_feed import read_feed
from curriculum_api.holiday_feed.infrastructure.holiday_mirror import (
    apply_changes,
    stored_holidays,
)
from curriculum_api.holiday_feed.infrastructure.sync_ledger import record_sync


def run_sync(source='auto', apply=True, url=BANK_HOLIDAYS_URL, *, invalidate_curriculum_cache):
    """Check GOV.UK, optionally write what moved, and record the check.

    Returns the summary the API and the command both report from. It never
    raises for an unreachable feed: that is a result -- ``status: 'error'`` --
    and it is recorded, because "we have not reached GOV.UK since Tuesday" is
    precisely the thing the page has to be able to say.
    """
    checked_at = datetime.utcnow()
    summary = {
        'status': 'ok',
        'source': catalogue_values.clean_str(source) or 'auto',
        'checkedAt': checked_at.isoformat(),
        'applied': False,
        'feedCount': 0,
        'added': [],
        'changed': [],
        'moved': [],
        'withdrawn': [],
        'agedOut': [],
        'unchanged': 0,
        'message': '',
    }

    if not database_reads.table_exists(HOLIDAYS_TABLE) and not calendar_holidays.in_use():
        summary['status'] = 'error'
        summary['message'] = (
            f'The {HOLIDAYS_TABLE} table does not exist. Apply '
            'sql/2026-09-13_curriculum_england_holidays.sql first.'
        )
        record_sync(summary)
        return summary

    try:
        incoming = read_feed(url)
    except FeedUnavailable as exc:
        summary['status'] = 'error'
        summary['message'] = str(exc)
        record_sync(summary)
        return summary

    try:
        stored = stored_holidays()
    except Exception as exc:  # pragma: no cover - a broken table is not a code path
        summary['status'] = 'error'
        summary['message'] = f'Could not read the {HOLIDAYS_TABLE} table: {exc}'
        record_sync(summary)
        return summary

    added, changed, withdrawn, aged_out = plan_changes(incoming, stored)
    moved, added, withdrawn = pair_moves(added, withdrawn)

    summary.update({
        'feedCount': len(incoming),
        'added': added,
        'changed': changed,
        'moved': moved,
        'withdrawn': withdrawn,
        'agedOut': aged_out,
        'unchanged': len(incoming) - len(added) - len(changed) - len(moved),
        'feedStart': min(incoming),
        'feedEnd': max(incoming),
    })

    if not apply:
        summary['message'] = 'Dry run: nothing was written.'
        return summary

    apply_changes(
        incoming,
        added=[*added, *moved],
        changed=changed,
        # A moved holiday leaves its old date behind unless it is removed here.
        removed=[*withdrawn, *({'date': item['previousDate']} for item in moved)],
        now=checked_at,
    )
    summary['applied'] = True

    if change_count(summary):
        # These are the dates every cohort and module schedule is built from, and
        # the curriculum payload holding them is cached. Without this a feed that
        # moved a holiday does not reach a single screen until the TTL expires.
        invalidate_curriculum_cache()

    record_sync(summary)
    return summary
