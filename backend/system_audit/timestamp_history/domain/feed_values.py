"""Feed values: the revision boundary guard, provenance labels, moments, outer filters and split titles."""

from __future__ import annotations

from datetime import timedelta

from system_audit.timestamp_history.domain.source_catalogue import UNIT


#: How far before a record type's first revision the recovered reading stops.
#: A save's own stamp can be written a moment before the revision that logs it
#: -- a stamp taken when the request began, a revision written as it ended --
#: so the very first logged save could otherwise also be recovered from its
#: timestamp just before the line. Losing these minutes of pre-log history,
#: once per record type, is the price of never showing one save twice.
BOUNDARY_GUARD = timedelta(minutes=5)


def _as_moment(value):
    """A moment as an aware UTC datetime, whatever the driver handed back.

    sqlite returns text and Postgres an aware datetime; the window's ``since``
    is a naive UTC one. Compared, all three have to mean the same instant.
    """
    from datetime import datetime, timezone
    if value is None or value == '':
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if isinstance(value, datetime) and value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def outer_filters(action='', search='', actor=''):
    """Applied over the whole window before anything is counted or paged."""
    where, params = [], []
    if action and action != 'all':
        where.append('action = %s')
        params.append(action)
    if actor:
        where.append("lower(coalesce(actor, '')) = %s")
        params.append(actor.lower())
    if search:
        needle = f'%{search.lower()}%'
        where.append(
            '(lower(title) like %s or lower(title_fallback) like %s or lower(context) like %s '
            "or lower(entity_id) like %s or lower(coalesce(actor, '')) like %s)"
        )
        params.extend([needle] * 5)
    return (' where ' + ' and '.join(where)) if where else '', params


PROVENANCE_REVISION = 'revision'
PROVENANCE_TIMESTAMPS = 'timestamps'


def split(value):
    """A joined title or context back into its non-empty parts."""
    return [part.strip() for part in str(value or '').split(UNIT) if part.strip()]
