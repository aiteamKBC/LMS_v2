"""Where a meeting stands with Microsoft, and the one action that retries it.

A Teams save is several operations (see ``teams_meeting_options_policy``): the
invitation and the dates are the calendar event; how the meeting runs -- the
lobby, recording, transcription, language (``settings``) and the presenter and
co-organiser roles (``roles``) -- is the onlineMeeting. When Microsoft refuses
the onlineMeeting write the save still keeps the invitation and the dates, and
leaves a ``teams_meeting_options_not_applied`` marker on the series naming the
groups still unapplied.

This module reads that marker into one of three states the page shows:

* ``saved``   -- nothing is waiting on Microsoft;
* ``pending`` -- option groups are waiting, with no refusal on record;
* ``failed``  -- Microsoft refused the last attempt (its HTTP status, code and
  request ID are kept).

and offers **Retry**, which re-sends only the pending groups and nothing else:

* no calendar event is read for a change or written, no date moves;
* nothing is sent to anybody -- the onlineMeeting PATCH carries no invitation,
  and no LMS email is sent;
* nothing is cancelled or deleted;
* a group is reported saved only after Microsoft's read-back of the meeting
  shows the requested values. An accepted write whose read-back fails or
  disagrees stays pending (or failed), never "saved".

The state reading, the read-back comparison and the retry itself live in
``curriculum_api/options_retry/`` and are re-exported here, so callers keep
importing them from this module. Only the endpoint stays: it reads through
``views``. Nothing patches names here, so there is no attribute forwarding.
"""
from __future__ import annotations

import logging

from django.http import JsonResponse
from django.views.decorators.http import require_POST
from login.permissions import require_role

from .options_retry.domain.option_state import (  # noqa: F401 - compatibility exports
    FAILED,
    PENDING,
    SAVED,
    UNVERIFIED,
    WEEK_MEETING_MARKERS,
    _is_marker,
    _is_week_marker,
    _text,
    microsoft_update_summary,
    pending_state,
)
from .options_retry.domain.option_confirmation import (  # noqa: F401 - compatibility exports
    confirm_options,
    expected_options,
    meetings_of,
)
from .options_retry.application.option_retry import (  # noqa: F401 - compatibility exports
    retry_options,
)

logger = logging.getLogger(__name__)


@require_role('admin', 'staff')
@require_POST
def teams_meeting_options_retry(request, live_session_id):
    """Staff only: re-send this meeting's pending settings/roles. No email, no dates, no cancellation."""
    from coach_api.shared.infrastructure.graph_client import has_graph_credentials, microsoft_graph_request
    from . import views as v

    if not has_graph_credentials():
        return JsonResponse({'error': 'Microsoft Graph credentials are not configured.',
                             'code': 'graph_not_configured'}, status=503)
    try:
        body, status = retry_options(v, microsoft_graph_request, _text(live_session_id))
    except Exception:
        logger.exception('Teams meeting options retry failed for %s', live_session_id)
        return JsonResponse({'error': 'The retry could not finish. Invitations and dates are unchanged.',
                             'code': 'retry_failed'}, status=502)
    response = JsonResponse(body, status=status)
    response['Cache-Control'] = 'no-store, private'
    return response
