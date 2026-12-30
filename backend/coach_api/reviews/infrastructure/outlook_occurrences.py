"""Read one linked Outlook occurrence from Microsoft Graph."""
from urllib.parse import quote

from coach_api.reviews.domain.outlook_occurrence import guest_booking


def event_mailbox(record, default):
    if guest_booking(record):
        from curriculum_api.recording_identities import microsoft_user
        return microsoft_user(record.owner_email)
    return default


def read_occurrence(mailbox, event_id):
    from coach_api.shared.infrastructure.graph_client import microsoft_graph_request
    path = f"users/{quote(mailbox, safe='')}/events/{quote(event_id, safe='')}"
    event = microsoft_graph_request('GET', path + '?$select=id,changeKey,iCalUId,subject,start,end,isCancelled,isAllDay,'
                                    'sensitivity,isOrganizer,organizer,attendees,onlineMeeting,onlineMeetingUrl,webLink',
                                    extra_headers={'Prefer': 'outlook.timezone="UTC", IdType="ImmutableId"'})
    if not isinstance(event, dict) or not event.get('id'):
        raise RuntimeError('Outlook returned an incomplete meeting.')
    return event
