"""Pure values: text and UTC instants, minute keys, join-link digests, JSON columns and meeting references."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone


def clean(value):
    return '' if value is None else str(value).strip()


def as_utc(value):
    """Aware UTC from a stored (naive UTC) timestamp, an aware one or ISO text."""
    if value is None or value == '':
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def minute_key(value):
    instant = as_utc(value)
    return instant.replace(second=0, microsecond=0).isoformat(timespec='minutes') if instant else ''


def iso(value):
    instant = as_utc(value)
    return instant.isoformat() if instant else ''


def join_ref(join_url):
    """A short, stable reference to a join link that is not the link itself.

    Join links are the capability to enter a meeting, so the log keeps a digest:
    two references are equal exactly when the links are, and the log can never
    leak a way in.
    """
    url = clean(join_url)
    return hashlib.sha256(url.encode('utf-8')).hexdigest()[:16] if url else ''


def parse_json(value, fallback):
    if value is None or value == '':
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def meeting_reference(event_id='', join_url='', online_meeting_id=''):
    return {'eventId': clean(event_id), 'onlineMeetingId': clean(online_meeting_id), 'joinRef': join_ref(join_url)}


def row_meeting_reference(row):
    return meeting_reference(row.get('graph_event_id'), row.get('join_url'), row.get('online_meeting_id'))
