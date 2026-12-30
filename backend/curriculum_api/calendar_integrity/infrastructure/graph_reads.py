"""The Microsoft Graph transport used for resolutions, and Graph event instants in UTC."""
from __future__ import annotations

from curriculum_api.calendar_integrity.domain.meeting_values import as_utc, clean


def graph():
    from coach_api.shared.infrastructure.graph_client import microsoft_graph_request
    return microsoft_graph_request


def graph_instant(item, field):
    value = (item or {}).get(field) or {}
    instant = as_utc(clean(value.get('dateTime')))
    if instant and clean(value.get('timeZone')) not in ('', 'UTC'):
        from curriculum_api.teams_calendar_checks import event_instant
        try:
            instant = event_instant(item, field)
        except Exception:
            return None
    return instant
