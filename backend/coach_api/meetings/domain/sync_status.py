"""What a Teams sync outcome means: delete results, meeting options and the warning the user is shown. Pure: no Django, DB or Graph."""

from coach_api.shared.domain.values import clean_text


TEAMS_SYNC_PERMISSION_MESSAGE = (
    "Teams calendar sync needs updated Microsoft permissions. "
    "The event was saved locally only; ask your Microsoft 365 administrator to grant the booking application calendar access to the organiser mailbox."
)


TEAMS_SYNC_NOT_CONFIGURED_MESSAGE = "Teams calendar sync is not configured. The event was saved locally only."


# A coach session is recorded and transcribed like a taught one: the recording is
# the learner's catch-up route and the transcript is what the audit trail reads.
# A calendar event alone only ever opens at the tenant defaults -- nothing
# recording, nothing transcribed -- so every event this app creates has these
# applied to the Teams meeting behind it.
COACH_MEETING_RECORDING = "record-transcribe"


COACH_MEETING_LOBBY_BYPASS = "everyone"


TEAMS_SYNC_TEMPORARY_MESSAGE = (
    "Teams calendar sync could not be completed. "
    "The event was saved locally only; try again later or ask an admin to check Microsoft permissions."
)


TEAMS_SYNC_LINK_MISSING_MESSAGE = (
    "Teams did not return a meeting link. The appointment is saved. "
    "Try scheduling again after Microsoft sync is available."
)


PROGRESS_REVIEW_REFRESH_WARNING = (
    "The meeting time was updated, but its attendees and details could not be refreshed. "
    "Try saving the booking again, or ask an admin to check Microsoft permissions."
)

def public_graph_sync_warning(raw_message: str | None) -> str:
    """Convert low-level Microsoft Graph errors into safe coach-facing copy."""
    message = clean_text(raw_message)
    if not message:
        return ""
    from coach_api.reviews.domain.outlook_occurrence import REVIEW_REQUIRED
    if message == REVIEW_REQUIRED:
        return message
    if message in {
        TEAMS_SYNC_PERMISSION_MESSAGE, TEAMS_SYNC_NOT_CONFIGURED_MESSAGE,
        TEAMS_SYNC_TEMPORARY_MESSAGE, TEAMS_SYNC_LINK_MISSING_MESSAGE,
        PROGRESS_REVIEW_REFRESH_WARNING,
    }:
        return message
    lowered = message.casefold()
    if "credentials are not configured" in lowered:
        return TEAMS_SYNC_NOT_CONFIGURED_MESSAGE
    if "erroraccessdenied" in lowered or "access is denied" in lowered or " 403 " in f" {lowered} ":
        return TEAMS_SYNC_PERMISSION_MESSAGE
    if "did not return a teams meeting link" in lowered or (
        "did not return" in lowered and "teams" in lowered
    ):
        return TEAMS_SYNC_LINK_MISSING_MESSAGE
    if "microsoft graph" in lowered or "microsoft token" in lowered:
        return TEAMS_SYNC_TEMPORARY_MESSAGE
    return TEAMS_SYNC_TEMPORARY_MESSAGE


# Outcomes of an external Graph calendar deletion, used by
# delete_calendar_event_from_graph_detailed. Kept coarse on purpose: the only
# question a caller ever has is "is the external event gone, and if not, is it
# safe to carry on".
GRAPH_DELETE_SUCCESS = "SUCCESS"            # Graph accepted the DELETE


GRAPH_DELETE_ALREADY_GONE = "ALREADY_GONE"  # 404/410 -- nothing left to cancel


GRAPH_DELETE_NOT_REQUIRED = "NOT_REQUIRED"  # no graph_event_id on the row


GRAPH_DELETE_FAILED = "FAILED"              # auth, permission, network, 5xx
