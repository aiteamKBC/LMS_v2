"""Push coach calendar events to Outlook through Microsoft Graph."""

import re
from coach_api.meetings.domain.sync_status import PROGRESS_REVIEW_REFRESH_WARNING
from django.db import DatabaseError
from django.db.models import Q
from learner_api.models import Employer, LearnerProfile
from coach_api.meetings.domain.sync_status import COACH_MEETING_LOBBY_BYPASS
from coach_api.meetings.domain.sync_status import COACH_MEETING_RECORDING
from coach_api.meetings.domain.sync_status import GRAPH_DELETE_ALREADY_GONE
from coach_api.meetings.domain.sync_status import GRAPH_DELETE_FAILED
from coach_api.meetings.domain.sync_status import GRAPH_DELETE_NOT_REQUIRED
from coach_api.meetings.domain.sync_status import GRAPH_DELETE_SUCCESS
from coach_api.meetings.domain.sync_status import TEAMS_SYNC_NOT_CONFIGURED_MESSAGE
from coach_api.meetings.domain.sync_status import public_graph_sync_warning
from coach_api.models import CoachCalendarEvent
from config.performance import stage as performance_stage
from coach_api.shared.domain.dates import format_date
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.graph_client import get_graph_settings
from coach_api.shared.infrastructure.graph_client import has_graph_credentials
from coach_api.shared.infrastructure.graph_client import microsoft_graph_request
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.domain.events import LEARNER_BOOKED_EVENT_TYPES
from coach_api.timetable.domain.events import TIMETABLE_DEFAULT_DURATION_MINUTES
from curriculum_api.meetings.application.meeting_option_composition import apply_teams_meeting_options
from datetime import datetime
from datetime import timedelta
from html import escape
from urllib import parse as urllib_parse


def build_graph_event_payload(record: CoachCalendarEvent, base_event: dict) -> dict:
    settings = get_graph_settings()
    if not record.scheduled_date or not record.scheduled_time:
        raise RuntimeError("Scheduled date and time are required before syncing to Microsoft Graph.")

    start_date_time = datetime.combine(record.scheduled_date, record.scheduled_time).replace(second=0, microsecond=0)
    end_date_time = start_date_time + timedelta(minutes=record.duration_minutes or TIMETABLE_DEFAULT_DURATION_MINUTES)
    learner_name = clean_text(record.learner_name) or "Learner"
    learner_email = clean_email(record.learner_email)
    source = clean_text(base_event.get("source")).lower()
    employer_email = clean_email(base_event.get("employerEmail") or base_event.get("managerEmail"))
    employer_name = clean_text(base_event.get("employerName") or base_event.get("employer")) or "Employer"
    title = clean_text(base_event.get("title")) or "Coaching Session"
    coach_name = clean_text(record.owner_name) or "Coach"
    scheduled_date_label = format_date(record.scheduled_date)
    scheduled_time_label = record.scheduled_time.strftime("%H:%M")
    duration_label = f"{record.duration_minutes or TIMETABLE_DEFAULT_DURATION_MINUTES} minutes"
    subject = (f"first session with {coach_name}-{learner_name}"
               if clean_text(record.event_type).lower() == "first-session"
               else f"{title} - {learner_name}")

    details = [
        ("Session", title),
        ("Learner", learner_name),
        ("Coach", coach_name),
        ("Date", scheduled_date_label),
        ("Time", scheduled_time_label),
        ("Duration", duration_label),
    ]
    if source in LEARNER_BOOKED_EVENT_TYPES:
        # The coach can also create Support bookings; their invitation must not
        # claim that the learner picked the slot. The organizer remains the coach.
        intro = (
            f"{coach_name} has scheduled this session for {scheduled_date_label} at {scheduled_time_label}."
            if source == "student-support" and base_event.get("_bookingInitiator") == "coach"
            else f"{learner_name} has booked this session for {scheduled_date_label} at {scheduled_time_label}."
        )
        if learner_email:
            details.append(("Learner email", learner_email))
        if clean_text(record.notes):
            details.append(("Notes", clean_text(record.notes)))
    else:
        intro = f"You have been invited to a scheduled {title.lower()}."
        details.append(("Target date", format_date(record.target_date)))
    if source == "progress-review" and employer_email:
        details.append(("Employer attendee", f"{employer_name} ({employer_email})"))

    # Each row is one <p> carrying "Label: value" as a single text flow rather
    # than a <table> with the label and value split across cells. Outlook shows
    # this invitation body as real HTML, but most other mail/calendar clients
    # (Gmail, Google Calendar, Apple Mail) render their own native invite card
    # and only show a plain-text reduction of this body underneath it -- one
    # that a <table> tends to collapse into "LabelValue" with no separator.
    # A colon baked into the text itself keeps that reduction readable too.
    detail_rows = "".join(
        f"<p style=\"margin:0 0 10px;font-size:14px;line-height:1.5;\">"
        f"<span style=\"color:#64748b;\">{escape(label)}:</span> "
        f"<span style=\"color:#0f172a;font-weight:600;\">{escape(value)}</span></p>"
        for label, value in details
        if clean_text(value)
    )
    body_content = (
        "<div style=\"font-family:Segoe UI,Arial,sans-serif;color:#0f172a;\">"
        "<div style=\"max-width:640px;background:#ffffff;border:1px solid #e2e8f0;border-radius:14px;overflow:hidden;\">"
        "<div style=\"padding:18px 24px;background:#123c69;color:#ffffff;\">"
        "<div style=\"font-size:12px;letter-spacing:1.5px;text-transform:uppercase;opacity:.8;\">KBC LMS</div>"
        f"<div style=\"margin-top:6px;font-size:20px;font-weight:700;\">{escape(title)}</div>"
        "</div>"
        "<div style=\"padding:22px 24px;\">"
        f"<p style=\"margin:0 0 18px;color:#334155;font-size:14px;line-height:1.6;\">{escape(intro)}</p>"
        "<div style=\"padding:12px 0;border-top:1px solid #e2e8f0;border-bottom:1px solid #e2e8f0;\">"
        f"{detail_rows}"
        "</div>"
        "<p style=\"margin:20px 0 0;color:#334155;font-size:13px;line-height:1.6;\">"
        "Please use the Microsoft Teams link included in this invitation to join the meeting.</p>"
        "<p style=\"margin:8px 0 0;color:#64748b;font-size:12px;line-height:1.5;\">"
        "If this time no longer works, please contact your coach before the scheduled start time.</p>"
        "</div>"
        "<div style=\"padding:14px 24px;background:#f8fafc;border-top:1px solid #e2e8f0;color:#94a3b8;font-size:11.5px;\">"
        "Sent via KBC LMS."
        "</div>"
        "</div>"
        "</div>"
    )

    payload = {
        "subject": subject,
        "start": {
            "dateTime": start_date_time.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": settings["timezone"],
        },
        "end": {
            "dateTime": end_date_time.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": settings["timezone"],
        },
        "body": {
            "contentType": "HTML",
            "content": body_content,
        },
        "isOnlineMeeting": True,
        "onlineMeetingProvider": "teamsForBusiness",
    }
    # Microsoft Graph documents transactionId specifically for suppressing
    # redundant event POSTs after an ambiguous client/network timeout. The
    # durable local operation UUID is stable for every retry of this booking.
    if not clean_text(record.graph_event_id) and record.operation_id:
        payload["transactionId"] = str(record.operation_id)
    attendees = []
    organizer = clean_email(graph_organizer_mailbox(record, base_event))

    def add_required_attendee(email_value: str, name_value: str, *, allow_organizer: bool = False) -> None:
        email = clean_email(email_value)
        if not email or (email == organizer and not allow_organizer):
            return
        if any(clean_email(a["emailAddress"]["address"]) == email for a in attendees):
            return
        attendees.append(
            {
                "emailAddress": {
                    "address": email,
                    "name": clean_text(name_value) or email,
                },
                "type": "required",
            }
        )

    add_required_attendee(learner_email, learner_name)
    if source == "progress-review":
        add_required_attendee(employer_email, employer_name)
    # Graph never emails the organizer, so the coach would otherwise only ever
    # find the session sitting on their calendar -- no invitation, nothing to
    # accept, and nothing to notice if the calendar view is not in front of
    # them. Inviting the coach alongside themselves is what actually sends the
    # mail, and every session type the coach organizes needs that.
    add_required_attendee(record.owner_email, coach_name, allow_organizer=True)

    if attendees:
        payload["attendees"] = attendees
    return payload


def graph_organizer_mailbox(record: CoachCalendarEvent, base_event: dict) -> str:
    """Which mailbox the Graph event is created on -- i.e. who organizes it.

    Graph never emails the organizer; the meeting just shows up on their
    calendar. Only the other attendees get an invite.

    Coach-calendar meetings are always owned by the coach/case owner mailbox.
    The learner (and, for PR, the employer) are invited as attendees.
    """
    if clean_text(record.graph_event_id) and clean_email(record.graph_organizer_email):
        return clean_email(record.graph_organizer_email)
    return clean_email(record.owner_email) or clean_email(record.learner_email)


# Microsoft appends the Teams join block (link, meeting ID, dial-in) to an
# event's body below a long rule of underscores. A body PATCH replaces the whole
# body, so that block is carried over from the live event rather than lost.
TEAMS_BODY_DIVIDER_RE = re.compile(r"_{40,}")


def graph_attendee_email(attendee: dict) -> str:
    return clean_email(((attendee or {}).get("emailAddress") or {}).get("address"))


def merge_teams_join_block(existing_body: str, lms_body: str, join_url: str = "") -> str:
    """The refreshed LMS card followed by Microsoft's own Teams join block."""
    html = existing_body or ""
    divider = TEAMS_BODY_DIVIDER_RE.search(html)
    if divider:
        start = html.rfind("<div", 0, divider.start())
        start = divider.start() if start < 0 else start
        end = html.lower().rfind("</body>")
        return lms_body + html[start:end if end > start else len(html)]
    if join_url:
        return lms_body + (
            "<p style=\"margin:16px 0 0;font-family:Segoe UI,Arial,sans-serif;font-size:14px;\">"
            f"Join the Microsoft Teams meeting: <a href=\"{escape(join_url)}\">{escape(join_url)}</a></p>"
        )
    return lms_body


def stale_employer_attendee_emails(existing_attendees: list[dict], keep_emails: set[str]) -> set[str]:
    """Attendees who are employer profiles but no longer this learner's employer.

    Only employer profiles are removed: anyone else the coach added to the
    meeting, and the learner, coach and current employer, always stay.
    """
    candidates = {graph_attendee_email(attendee) for attendee in existing_attendees} - keep_emails - {""}
    if not candidates:
        return set()
    query = Q()
    for email in candidates:
        query |= Q(email__iexact=email)
    matches = Employer.objects.filter(query).values_list("email", flat=True)
    return {clean_email(email) for email in matches} & candidates


def refreshed_progress_review_fields(
    record: CoachCalendarEvent, event_path: str, payload: dict, employer_email: str = "",
) -> dict:
    """Body and attendee changes that bring a rescheduled Progress Review up to date.

    The time-only PATCH kept the original body and attendees, so an employer
    who had since been replaced kept receiving the update -- with the old date
    still printed in its details. Raises RuntimeError/TimeoutError/DatabaseError when the
    live event or the employer list cannot be read; the caller then keeps the
    time-only update and reports the partial result.
    """
    current = microsoft_graph_request("GET", f"{event_path}?$select=body,attendees")
    if not isinstance(current, dict) or not isinstance(current.get("attendees"), list):
        raise RuntimeError("Microsoft Graph did not return the meeting's attendees.")
    managed = payload.get("attendees") or []
    managed_emails = {graph_attendee_email(attendee) for attendee in managed} - {""}
    # Remove a replaced employer only when the current one is known: a failed or
    # empty lookup must not leave the review without any employer invited.
    stale = stale_employer_attendee_emails(current["attendees"], managed_emails) if employer_email else set()
    attendees = [
        {"emailAddress": attendee.get("emailAddress"), "type": attendee.get("type") or "required"}
        for attendee in current["attendees"]
        if graph_attendee_email(attendee) and graph_attendee_email(attendee) not in stale
    ]
    present = {graph_attendee_email(attendee) for attendee in attendees}
    attendees.extend(attendee for attendee in managed if graph_attendee_email(attendee) not in present)
    body = merge_teams_join_block(
        clean_text((current.get("body") or {}).get("content")),
        payload["body"]["content"],
        clean_text(record.meeting_link),
    )
    return {"attendees": attendees, "body": {"contentType": "HTML", "content": body}}


def with_progress_review_employer(record: CoachCalendarEvent, base_event: dict) -> dict:
    """Add the learner's current employer to a Progress Review event that lacks one.

    Reviews projected from stored booking records (rather than the Curriculum
    schedule) carry no employer fields, so their invitation went out without
    the employer. Resolve it the same way the Curriculum path does: from the
    learner's linked Employer, then the source row's contact columns.
    """
    if clean_text(base_event.get("source")).lower() != "progress-review":
        return base_event
    if clean_email(base_event.get("employerEmail") or base_event.get("managerEmail")):
        return base_event
    try:
        from coach_api.caseload.infrastructure.profiles import resolve_caseload_source_row
        from coach_api.timetable.application.events import learner_employer_attendee
        learner = LearnerProfile.objects.filter(pk=record.learner_id).first()
        attendee = learner_employer_attendee(learner, resolve_caseload_source_row(learner)) if learner else {}
    except DatabaseError as exc:
        logger.warning("Could not resolve the Progress Review employer for %s: %s", record.event_key, exc)
        return base_event
    if not attendee:
        return base_event
    return {**base_event, "employer": attendee["name"], "employerName": attendee["name"],
            "employerEmail": attendee["email"]}


def translate_outlook_event_id(organizer_mailbox, source_id, source_type, target_type):
    """Translate one Outlook ID, rejecting missing or ambiguous responses."""
    from coach_api.graph_transport import UnresolvedOutlookIdentity

    owner_key = urllib_parse.quote(organizer_mailbox, safe="")
    result = microsoft_graph_request(
        "POST", f"users/{owner_key}/translateExchangeIds",
        payload={"inputIds": [source_id], "sourceIdType": source_type,
                 "targetIdType": target_type},
    )
    values = result.get("value") if isinstance(result, dict) else None
    matches = [row for row in values or [] if isinstance(row, dict)
               and row.get("sourceId") == source_id and clean_text(row.get("targetId"))]
    if len(matches) != 1:
        message = "The saved Outlook meeting identity could not be resolved."
        # Graph can return HTTP 200 with an error for an individual source ID.
        # Do not slow down retries for outages, other IDs or ambiguous responses.
        entry = values[0] if isinstance(values, list) and len(values) == 1 else None
        details = entry.get("errorDetails") if isinstance(entry, dict) else None
        if values == [] or (isinstance(details, dict) and entry.get("sourceId") == source_id
                            and details.get("code") in {"NotFound", "ErrorItemNotFound", "ErrorInvalidIdMalformed"}):
            raise UnresolvedOutlookIdentity(message)
        raise RuntimeError(message)
    return clean_text(matches[0]["targetId"])


def moved_outlook_event_id(record: CoachCalendarEvent, organizer_mailbox: str) -> str:
    """Resolve a moved legacy event without mistaking a 404 for cancellation."""
    from coach_api.graph_transport import GraphRequestError

    owner_key = urllib_parse.quote(organizer_mailbox, safe="")
    old_id = clean_text(record.graph_event_id)
    stable_id = clean_text(record.graph_immutable_event_id)
    if not stable_id:
        stable_id = translate_outlook_event_id(organizer_mailbox, old_id,
                                                "restId", "restImmutableEntryId")
    current_id = translate_outlook_event_id(organizer_mailbox, stable_id,
                                             "restImmutableEntryId", "restId")
    if current_id == old_id:
        raise RuntimeError("The saved Outlook meeting is unavailable. Its old time remains reserved.")
    try:
        current = microsoft_graph_request(
            "GET", f"users/{owner_key}/events/{urllib_parse.quote(current_id, safe='')}?$select=id,onlineMeeting",
        )
    except GraphRequestError as exc:
        if exc.status_code in {404, 410}:
            raise RuntimeError("The saved Outlook meeting is unavailable. Its old time remains reserved.") from exc
        raise
    join_url = clean_text((current.get("onlineMeeting") or {}).get("joinUrl"))
    if (clean_text(current.get("id")) != current_id
            or not clean_text(record.meeting_link)
            or join_url != clean_text(record.meeting_link)):
        raise RuntimeError("The moved Outlook meeting could not be matched to this booking.")
    return current_id


@performance_stage('graph_teams')
def sync_calendar_event_to_graph(record: CoachCalendarEvent, base_event: dict) -> str:
    from coach_api.reviews.domain.outlook_occurrence import ORGANIZER_NOTICE, guest_booking
    if guest_booking(record):
        return ORGANIZER_NOTICE
    if not has_graph_credentials():
        return TEAMS_SYNC_NOT_CONFIGURED_MESSAGE

    base_event = with_progress_review_employer(record, base_event)
    payload = build_graph_event_payload(record, base_event)
    organizer_mailbox = graph_organizer_mailbox(record, base_event)
    owner_key = urllib_parse.quote(organizer_mailbox, safe="")
    # The meeting this booking already had, if any. A reschedule PATCHes only
    # subject/start/end, and Microsoft keeps the same onlineMeeting for it.
    previous_event_id = clean_text(record.graph_event_id)
    previous_join_url = clean_text(record.meeting_link)
    refresh_warning = ""
    try:
        if clean_text(record.graph_event_id):
            # A reschedule keeps the same event and Teams meeting. Most sessions
            # PATCH only subject/start/end; a Progress Review also refreshes its
            # details and attendees, so a replaced employer stops being invited
            # and the new one is, while Microsoft's join block is kept.
            full_payload = payload
            payload = {key: full_payload[key] for key in ('subject', 'start', 'end')}
            event_key = urllib_parse.quote(record.graph_event_id, safe="")
            event_path = f"users/{owner_key}/events/{event_key}"
            if (clean_text(base_event.get("source")).lower() == "progress-review"
                    and clean_text(base_event.get("importedReviewType")).casefold() != "personal support plan"):
                try:
                    payload.update(refreshed_progress_review_fields(
                        record, event_path, full_payload,
                        clean_email(base_event.get("employerEmail") or base_event.get("managerEmail")),
                    ))
                except (RuntimeError, TimeoutError, DatabaseError) as exc:
                    logger.warning("Could not refresh Progress Review meeting details for %s: %s",
                                   record.event_key, exc)
                    refresh_warning = PROGRESS_REVIEW_REFRESH_WARNING
            try:
                response = microsoft_graph_request("PATCH", event_path, payload=payload)
            except RuntimeError as exc:
                from coach_api.graph_transport import GraphRequestError
                if not isinstance(exc, GraphRequestError) or exc.status_code not in {404, 410}:
                    raise
                # A regular Outlook ID can change after a move. Translate it
                # and verify the Teams join URL before retrying the same PATCH.
                current_id = moved_outlook_event_id(record, organizer_mailbox)
                event_key = urllib_parse.quote(current_id, safe="")
                event_path = f"users/{owner_key}/events/{event_key}"
                response = microsoft_graph_request("PATCH", event_path, payload=payload)
            if not response:
                response = microsoft_graph_request(
                    "GET",
                    f"users/{owner_key}/events/{event_key}",
                )
        else:
            response = microsoft_graph_request(
                "POST",
                f"users/{owner_key}/events",
                payload=payload,
            )
    except RuntimeError as exc:
        logger.exception("Unable to sync coach timetable event to Microsoft Graph")
        return public_graph_sync_warning(str(exc))

    response_event_id = clean_text(response.get("id")) or clean_text(record.graph_event_id)
    online_meeting = response.get("onlineMeeting") or {}
    response_web_link = clean_text(response.get("webLink"))
    response_join_url = clean_text(online_meeting.get("joinUrl"))

    if response_event_id and not (response_join_url or response_web_link):
        event_key = urllib_parse.quote(response_event_id, safe="")
        try:
            refreshed_response = microsoft_graph_request(
                "GET",
                f"users/{owner_key}/events/{event_key}",
            )
        except RuntimeError:
            refreshed_response = {}

        if refreshed_response:
            response = refreshed_response
            online_meeting = response.get("onlineMeeting") or {}
            response_event_id = clean_text(response.get("id")) or response_event_id
            response_web_link = clean_text(response.get("webLink"))
            response_join_url = clean_text(online_meeting.get("joinUrl"))

    record.graph_event_id = response_event_id
    if response_event_id and record.event_type in {"mcr", "progress-review"}:
        if response_event_id != previous_event_id:
            record.graph_immutable_event_id = ""
        if not record.graph_immutable_event_id:
            try:
                stable_event = microsoft_graph_request(
                    "GET", f"users/{owner_key}/events/{urllib_parse.quote(response_event_id, safe='')}?$select=id",
                    extra_headers={"Prefer": 'IdType="ImmutableId"'},
                )
                if isinstance(stable_event, dict):
                    stable_id = clean_text(stable_event.get("id"))
                    if stable_id and stable_id != response_event_id:
                        record.graph_immutable_event_id = stable_id
            except RuntimeError:
                # The appointment itself succeeded. A missing stable ID means
                # later external cancellation must be reviewed, not guessed.
                logger.warning("Could not obtain stable Outlook event identity")
    record.graph_organizer_email = organizer_mailbox if response_event_id else ""
    record.meeting_provider = "Microsoft Teams" if (response_event_id or response_join_url or response_web_link) else ""
    record.meeting_link = response_join_url or record.meeting_link or response_web_link
    record.graph_web_link = response_web_link or record.graph_web_link

    # The booking is already saved and invited by this point. These options are
    # the difference between a session that records and transcribes itself and one
    # that opens with nothing running. Graph hands out a new online meeting, at the
    # tenant defaults, whenever an event gets one -- so they are applied to a new
    # meeting, or when Microsoft returns a different join link. A reschedule of the
    # same meeting sends no options PATCH: it changed none of them, and re-sending
    # them only turned an intermittent organiser 403 into a warning on a booking
    # that had worked (reapply_coach_teams_lobby repairs older meetings on demand).
    # A deployment without OnlineMeetings.ReadWrite.All and an application access
    # policy is logged, not surfaced: the meeting itself works.
    new_online_meeting = not previous_event_id or response_join_url != previous_join_url
    if response_join_url and new_online_meeting:
        applied, _meeting, option_warnings = apply_teams_meeting_options(
            organizer_mailbox,
            response_join_url,
            recording=COACH_MEETING_RECORDING,
            lobby_bypass=COACH_MEETING_LOBBY_BYPASS,
            attendees=[
                clean_text((attendee.get("emailAddress") or {}).get("address"))
                for attendee in payload.get("attendees") or []
            ],
        )
        if not applied:
            logger.warning(
                "Coach Teams meeting created without its recording options: %s",
                "; ".join(clean_text(warning.get("message")) for warning in option_warnings),
            )
    return refresh_warning


def delete_calendar_event_from_graph_detailed(record: CoachCalendarEvent) -> tuple[str, str]:
    """Cancel one row's external Microsoft event, reporting what happened.

    The single implementation of "remove this event from Microsoft"; both
    delete_calendar_event_from_graph (coach-facing, returns sanitised copy) and
    the cleanup_legacy_reviews management command go through here, so there is
    never a second Graph path to keep in step.

    Returns (outcome, detail). ``detail`` is the RAW Graph diagnostic, which is
    what makes the outcome classifiable at all -- public_graph_sync_warning
    deliberately collapses 404 and 500 into the same coach-facing sentence, so
    a caller that must tell "already deleted" from "server error" cannot use it.

    A missing graph_event_id is NOT_REQUIRED, not a failure: a row can carry a
    meeting_link or graph_web_link with no event id, and there is nothing
    addressable to delete.
    """
    if not clean_text(record.graph_event_id):
        return GRAPH_DELETE_NOT_REQUIRED, ""
    from coach_api.reviews.domain.outlook_occurrence import ORGANIZER_NOTICE, guest_booking
    if guest_booking(record):
        return GRAPH_DELETE_FAILED, ORGANIZER_NOTICE
    if not has_graph_credentials():
        return GRAPH_DELETE_FAILED, "Microsoft Graph credentials are not configured."

    # The event lives on whichever mailbox organized it. New coach-calendar
    # events use the coach/owner mailbox; older rows may still carry a different
    # graph_organizer_email, so keep respecting the stored organizer. Never
    # inferred from the learner.
    mailbox = clean_text(record.graph_organizer_email) or clean_text(record.owner_email)
    if not mailbox:
        return GRAPH_DELETE_FAILED, "No organizer mailbox stored on this row."
    owner_key = urllib_parse.quote(mailbox, safe="")
    event_key = urllib_parse.quote(record.graph_event_id, safe="")
    try:
        microsoft_graph_request("DELETE", f"users/{owner_key}/events/{event_key}")
    except RuntimeError as exc:
        detail = str(exc)
        # microsoft_graph_request formats HTTPError as "... failed: HTTP <code>; ..."
        if "HTTP 404" in detail or "HTTP 410" in detail or "ErrorItemNotFound" in detail:
            return GRAPH_DELETE_ALREADY_GONE, detail
        logger.exception("Unable to delete coach timetable event from Microsoft Graph")
        return GRAPH_DELETE_FAILED, detail
    return GRAPH_DELETE_SUCCESS, ""


def delete_calendar_event_from_graph(record: CoachCalendarEvent) -> str:
    """Coach-facing wrapper: '' when there is nothing to worry about, else a
    safe sentence. Behaviour is unchanged from before this was split -- an
    already-deleted event still reports no warning, which is what every
    existing caller expects."""
    outcome, detail = delete_calendar_event_from_graph_detailed(record)
    if outcome == GRAPH_DELETE_FAILED:
        return public_graph_sync_warning(detail)
    return ""
