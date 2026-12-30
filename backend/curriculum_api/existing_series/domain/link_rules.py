"""What a request to attach an existing Microsoft series must carry before anything is
read: the original https Teams link, the saved weeks to link and an optional calendar
mailbox, checked with the error each refusal raises. Also the statuses that no longer
hold a series, the review token salt and the stable digest used to prove a review did
not change.
"""
from __future__ import annotations

import hashlib
import json
from urllib.parse import urlsplit


SALT = 'curriculum.existing-teams-series.v1'
OFF = {'cancelled', 'canceled', 'deleted', 'failed', 'superseded'}


class LinkError(ValueError):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def text(value):
    return str(value or '').strip()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def request_values(payload):
    link = text(payload.get('link'))
    try:
        url = urlsplit(link)
        if url.port not in (None, 443):
            raise ValueError()
    except ValueError as exc:
        raise LinkError('Paste a valid original Teams meeting link.', 400) from exc
    if (url.scheme != 'https' or url.hostname not in {'teams.microsoft.com', 'teams.cloud.microsoft'}
            or url.username or url.password or len(link) > 8192):
        raise LinkError('Paste the original https://teams.microsoft.com meeting link.', 400)
    raw = payload.get('weekIds')
    if not isinstance(raw, list) or not raw or len(raw) > 200 or any(not isinstance(x, str) for x in raw):
        raise LinkError('Choose the saved live-session weeks to link.', 400)
    weeks = sorted(set(text(x) for x in raw if text(x)))
    mailbox = text(payload.get('calendarMailbox'))
    if not weeks or len(mailbox) > 254 or any(x in mailbox for x in ('/', '\\', '?', '#')):
        raise LinkError('Check the selected weeks and calendar mailbox.', 400)
    return {'link': link, 'weekIds': weeks, 'calendarMailbox': mailbox}
