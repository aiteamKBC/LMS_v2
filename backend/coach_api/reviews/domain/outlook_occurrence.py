"""Identify the one Outlook occurrence that an LMS review booking is linked to.

Pure rules over a Microsoft Graph event payload and a booking's request key: no
Django, no I/O. ``coach_api.outlook_review_links`` re-exports every name here.
"""
import hashlib
from urllib.parse import urlsplit

PREFIX = 'outlook-review:'
ORGANIZER_NOTICE = 'This meeting is managed by its Outlook organizer. Change or cancel it in the original calendar.'
# Stored as last_graph_sync_error when the Outlook occurrence no longer proves the booking.
REVIEW_REQUIRED = (
    "The Outlook event for this Review differs from LMS or could not be confirmed. "
    "The LMS time remains reserved until the booking is reviewed."
)


def clear_link_marker(record):
    """Free this occurrence when its booking is cancelled, preserving other request keys."""
    if str(getattr(record, 'idempotency_key', '') or '').startswith(PREFIX):
        record.idempotency_key = ''
        return ['idempotency_key']
    return []


def guest_booking(record):
    return bool(record and str(getattr(record, 'idempotency_key', '') or '').startswith(PREFIX + 'guest:'))


def attendee_emails(event):
    invitees = {str((person.get('emailAddress') or {}).get('address') or '').strip().casefold()
               for person in event.get('attendees') or []}
    invitees.discard('')
    return invitees


def organizer(event):
    return str(((event.get('organizer') or {}).get('emailAddress') or {}).get('address') or '').strip().lower()


def occurrence_keys(event):
    uid = event.get('iCalUId')
    if not uid:
        return ()
    digest = hashlib.sha256(uid.encode()).hexdigest()
    return (PREFIX + 'owner:' + digest, PREFIX + 'guest:' + digest)


def teams_url(event):
    value = (event.get('onlineMeeting') or {}).get('joinUrl') or event.get('onlineMeetingUrl') or ''
    parsed = urlsplit(value)
    return value if parsed.scheme == 'https' and parsed.hostname in {
        'teams.microsoft.com', 'teams.cloud.microsoft', 'teams.live.com',
    } and not parsed.username and not parsed.password else ''


def linkable(event):
    return bool(not event.get('isCancelled') and not event.get('isAllDay')
                and event.get('sensitivity', 'normal') == 'normal' and organizer(event)
                and occurrence_keys(event) and teams_url(event))
