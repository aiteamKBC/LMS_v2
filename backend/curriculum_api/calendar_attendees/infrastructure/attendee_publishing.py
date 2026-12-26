"""Write an event's invitation list through the caller's Graph request: drop people silently first, then publish and confirm the list."""
from urllib.parse import quote

from curriculum_api.calendar_attendees.domain.attendee_lists import (
    attendee_addresses,
    attendee_differences,
    attendees_already_match,
    event_organizer_address,
    unconfirmed_attendee_detail,
)


SILENT_INVITE_HEADERS = {'Prefer': 'outlook.send-invitations="none"'}


def remove_attendees_silently(request, owner, event, attendees):
    """Take the people a save drops off a meeting without Microsoft telling them.

    Exchange sends a cancellation to anyone removed by a write it announces, so
    an update that emails everyone would also cancel the meeting for whoever it
    dropped -- a cancellation nobody pressed Cancel for. Removing them first,
    under the silent preference, leaves the announced write with only the
    people still on the meeting. Returns the event as it now stands and
    whether anybody was removed.
    """
    organizer = event_organizer_address(event)
    wanted = attendee_addresses(attendees) | ({organizer} - {''})
    current = [item for item in (event or {}).get('attendees') or [] if attendee_addresses([item])]
    remaining = [item for item in current if attendee_addresses([item]) <= wanted]
    if len(remaining) == len(current):
        return event, False
    payload = []
    for item in remaining:
        address = item.get('emailAddress') or {}
        entry = {'address': address.get('address')}
        if address.get('name'):
            entry['name'] = address['name']
        payload.append({'emailAddress': entry, 'type': item.get('type') or 'required'})
    request('PATCH', f'users/{owner}/events/{quote(event["id"], safe="")}',
            payload={'attendees': payload}, extra_headers=SILENT_INVITE_HEADERS)
    return {**event, 'attendees': remaining}, True


def publish_attendees(request, owner, event, attendees, *, extra_headers=None, always=False):
    """An attendee-only patch avoids reapplying the recurrence on people saves.

    Returns whether the invitation list was actually written. A caller that
    re-verifies the calendar afterwards only has to do so when something was
    sent; an unchanged list leaves the calendar exactly as the verification
    before this call found it -- and, because nothing is written, Microsoft has
    nothing to mail either.

    ``extra_headers`` carries the caller's invitation preference, so that
    correcting who belongs to a meeting and deciding whether Microsoft announces
    it stay two separate decisions. Membership is never traded for silence.

    ``always`` writes even when the list already matches. A session created
    silently already has its people on it, and skipping the write there would
    leave a meeting whose attendees are correct and whose attendees were never
    told -- Microsoft only delivers a meeting to someone when something is sent.
    """
    if extra_headers is None:
        # Announced: anybody it drops goes first, silently, and the write that
        # follows still announces itself to everyone who stays.
        event, removed = remove_attendees_silently(request, owner, event, attendees)
        always = always or removed
    organizer = event_organizer_address(event)
    if not always and attendees_already_match(attendees, event.get('attendees'), organizer):
        return False
    path = f'users/{owner}/events/{quote(event["id"], safe="")}'
    request('PATCH', path, payload={'attendees': attendees}, extra_headers=extra_headers)
    confirmed = request('GET', path)
    missing, extra = attendee_differences(
        attendees, confirmed.get('attendees'), organizer or event_organizer_address(confirmed),
    )
    if missing or extra:
        raise RuntimeError(
            'Microsoft did not confirm the full invitation list '
            f'({unconfirmed_attendee_detail(missing, extra)}). Check the calendar before retrying.'
        )
    return True
