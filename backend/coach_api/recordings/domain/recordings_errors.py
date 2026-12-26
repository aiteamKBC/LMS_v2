"""Safe calendar diagnostics. Never return Graph bodies, paths or identifiers."""
import re
from urllib.error import HTTPError, URLError

from coach_api.graph_transport import GraphRequestError


class CalendarOccurrenceChanged(ValueError):
    """The fetched calendar entry no longer identifies the saved occurrence."""


class IncompleteCalendar(ValueError):
    """None of the returned entries can provide a usable calendar window."""


class ExternalMeetingTenant(PermissionError):
    """The meeting owner belongs to another Microsoft tenant."""


class TeamsMeetingUnavailable(ValueError):
    """Microsoft did not return one verified Teams meeting identity."""


class MissingReviewOccurrence(RuntimeError):
    """A previously flagged booking still has no resolvable Outlook occurrence."""

    def __init__(self, start):
        super().__init__('Outlook review occurrence still needs verification.')
        self.start = start


def evidence_failure(error):
    """Actionable recording failures without disclosing Graph paths or bodies."""
    if isinstance(error, CalendarOccurrenceChanged):
        return {'code': 'evidence_occurrence_changed', 'retryable': False}
    if isinstance(error, ExternalMeetingTenant):
        return {'code': 'evidence_external_tenant', 'retryable': False}
    if isinstance(error, TeamsMeetingUnavailable):
        return {'code': 'evidence_meeting_unresolved', 'retryable': False}
    if isinstance(error, PermissionError):
        return {'code': 'access_revoked', 'retryable': False}
    failure = calendar_failure(error)
    codes = {'calendar_not_found': 'evidence_meeting_unresolved',
             'calendar_request_rejected': 'evidence_request_rejected',
             'calendar_mailbox_unavailable': 'evidence_meeting_unresolved',
             'calendar_access_denied': 'evidence_access_denied',
             'calendar_throttled': 'evidence_throttled', 'calendar_timeout': 'evidence_timeout'}
    return {**failure, 'code': codes.get(failure['code'], 'evidence_unavailable')}


def calendar_failure(error):
    if isinstance(error, IncompleteCalendar):
        return {'code': 'calendar_incomplete', 'retryable': False}
    cause = error
    seen = set()
    while cause.__cause__ is not None and id(cause) not in seen:
        seen.add(id(cause))
        cause = cause.__cause__
    # A transport error can carry a status without a nested HTTPError.
    # Only accept a status from a known transport and keep its message private.
    status = error.status_code if isinstance(error, GraphRequestError) else None
    if isinstance(cause, HTTPError):
        status = cause.code
    diagnostics = str(error).split('; message=', 1)[0]
    unsupported = re.search(r'\bcode=(?:Error)?MailboxNotEnabledForRESTAPI\b', diagnostics)
    if status in (400, 404) and unsupported:
        return {'code': 'calendar_mailbox_unavailable', 'retryable': False}
    if status in (400, 404):
        return {'code': 'calendar_not_found' if status == 404 else 'calendar_request_rejected', 'retryable': False}
    if status in (401, 403):
        return {'code': 'calendar_access_denied', 'retryable': False}
    if status == 429:
        return {'code': 'calendar_throttled', 'retryable': True}
    if isinstance(cause, TimeoutError) or (isinstance(cause, URLError) and isinstance(cause.reason, TimeoutError)):
        return {'code': 'calendar_timeout', 'retryable': True}
    return {'code': 'calendar_read_failed', 'retryable': True}
