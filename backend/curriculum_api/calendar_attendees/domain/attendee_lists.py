"""Invitation lists compared the way Microsoft stores them: addresses, the organizer, exact matches, real differences and a message naming them."""

def attendee_addresses(items):
    """The email addresses on an invitation list, however each entry is written."""
    found = set()
    for item in items or []:
        raw = (item.get('emailAddress') or {}).get('address') if isinstance(item, dict) else item
        address = str(raw or '').strip().lower()
        if address:
            found.add(address)
    return found


def event_organizer_address(event):
    """The mailbox that owns an event, as Microsoft reports it."""
    organizer = (event or {}).get('organizer') or {}
    return str((organizer.get('emailAddress') or {}).get('address') or '').strip().lower()


def attendees_already_match(requested, confirmed, organizer=''):
    """Whether an event already holds exactly the people a save wants on it.

    Strict, because this decides whether to write at all: swapping one invitee
    for another is a real change to make, and only the organizer -- who is
    never an attendee of their own event -- is left out of the comparison.
    """
    owner = {str(organizer or '').strip().lower()} - {''}
    return attendee_addresses(requested) - owner == attendee_addresses(confirmed) - owner


def attendee_differences(requested, confirmed, organizer=''):
    """What is really missing from, or extra on, Microsoft's copy of a list.

    Microsoft does not always store an address exactly as it was sent. An
    internal alias comes back as that mailbox's primary address, and a
    meeting's own organizer is never listed among its attendees. Neither means
    an invitation was lost, yet a character-by-character comparison read both
    as a failed publish -- so one pasted alias could block every later people
    save on that module, including removing somebody.

    So the organizer is not expected back, and each requested address
    Microsoft answered with an address of its own is paired with it: one
    mailbox under the spelling Microsoft chose, not a lost learner and not a
    gate-crasher. Whatever is still unaccounted for is returned, and it is
    genuinely wrong.
    """
    owner = {str(organizer or '').strip().lower()} - {''}
    wanted = attendee_addresses(requested) - owner
    held = attendee_addresses(confirmed) - owner
    missing, extra = sorted(wanted - held), sorted(held - wanted)
    paired = min(len(missing), len(extra))
    return missing[paired:], extra[paired:]


def unconfirmed_attendee_detail(missing, extra):
    """Name the addresses, so a real failure can be acted on from the message."""
    parts = []
    if missing:
        parts.append('not invited: ' + ', '.join(missing))
    if extra:
        parts.append('invited but not requested: ' + ', '.join(extra))
    return '; '.join(parts)
