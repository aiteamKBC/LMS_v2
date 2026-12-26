"""What changed between the GOV.UK feed and the mirror: added, changed, withdrawn and
aged out, a moved holiday paired back into one move, and a stored timestamp read as UTC.
"""

from __future__ import annotations

from datetime import datetime, timezone

from curriculum_api.catalogue.domain import values as catalogue_values


def plan_changes(incoming, stored):
    """The four buckets: added, changed, withdrawn, aged out.

    ``stored`` is keyed by date, as ``stored_holidays`` returns it. Nothing is
    written here -- this is the part the dry run also runs.
    """
    added = []
    changed = []
    for holiday_date, item in sorted(incoming.items()):
        row = stored.get(holiday_date)
        if not row:
            added.append(item)
            continue
        was = {
            'title': catalogue_values.clean_str(row.get('title')),
            'notes': catalogue_values.clean_str(row.get('notes')),
            'bunting': bool(row.get('bunting')),
        }
        if (was['title'], was['notes'], was['bunting']) != (item['title'], item['notes'], item['bunting']):
            changed.append({**item, 'previous': was})

    # The span GOV.UK is currently publishing. A date we hold inside it that the
    # feed does not list has been withdrawn; one before it has merely aged out of
    # the rolling window. There is no "after": the feed always reaches further
    # forward than anything we could already be holding from it.
    feed_start = min(incoming)
    withdrawn = []
    aged_out = []
    for holiday_date, row in sorted(stored.items()):
        if not holiday_date or holiday_date in incoming:
            continue
        item = {
            'id': catalogue_values.clean_str(row.get('id')),
            'title': catalogue_values.clean_str(row.get('title')),
            'date': holiday_date,
            'notes': catalogue_values.clean_str(row.get('notes')),
            'bunting': bool(row.get('bunting')),
        }
        (aged_out if holiday_date < feed_start else withdrawn).append(item)

    return added, changed, withdrawn, aged_out


def pair_moves(added, withdrawn):
    """Rejoin a holiday that changed date into a single reported move.

    The feed is keyed by date, so a holiday GOV.UK reschedules leaves as one
    withdrawal and arrives as one addition. Reporting them apart is accurate and
    useless: "Boxing Day removed, Boxing Day added" is one fact, and the fact is
    the new date.

    Matched on the same title in the same year, which is as far as the data
    allows -- the feed carries no identifier beyond the date. Anything unmatched
    stays in its own bucket, so the totals never change.
    """
    remaining = list(withdrawn)
    moves = []
    still_added = []
    for item in added:
        match = next(
            (
                gone for gone in remaining
                if gone['title'].casefold() == item['title'].casefold()
                and gone['date'][:4] == item['date'][:4]
            ),
            None,
        )
        if match is None:
            still_added.append(item)
            continue
        remaining.remove(match)
        moves.append({**item, 'previousDate': match['date'], 'previousId': match['id']})
    return moves, still_added, remaining


def change_count(summary):
    """How many holidays this check actually moved, in any direction."""
    return sum(len(summary.get(key) or []) for key in ('added', 'changed', 'moved', 'withdrawn'))


def as_datetime(value):
    """A stored timestamp as a naive UTC datetime, or ``None``.

    SQLite hands back text and PostgreSQL a tz-aware datetime; the interval
    arithmetic here needs one kind, and everything written by this module is UTC.
    """
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value
        # UTC, not the server's local zone (tz=None): the interval arithmetic
        # compares this with datetime.utcnow().
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    text = catalogue_values.clean_str(value).replace('Z', '').replace('T', ' ')
    for pattern in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(text[:26], pattern)
        except ValueError:
            continue
    return None
