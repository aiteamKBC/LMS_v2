"""Read a coach meeting's attendance and transcripts from Microsoft Graph."""

from coach_api.caseload.infrastructure.profiles import resolve_caseload_source_row
from coach_api.meetings.domain.attendance import coach_attendance_match_value
from coach_api.meetings.domain.attendance import coach_attendance_record_matches_expected
from coach_api.meetings.domain.transcripts import coach_meeting_transcript_text
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_ARTIFACT_ENDPOINTS
from coach_api.meetings.infrastructure.graph_records import serialize_coach_meeting_artifact
from coach_api.meetings.infrastructure.graph_records import serialize_coach_meeting_attendance_report
from coach_api.models import CoachCalendarEvent
from coach_api.review_attendance_policy import is_review_event
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_person_name
from coach_api.shared.infrastructure.graph_client import get_graph_settings
from coach_api.shared.infrastructure.graph_client import has_graph_credentials
from coach_api.shared.infrastructure.graph_client import microsoft_graph_request
from coach_api.shared.infrastructure.graph_client import microsoft_graph_token
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.events import learner_employer_attendee
from coach_api.timetable.infrastructure.calendar_records import fetch_calendar_event_records
from curriculum_api.catalogue.domain.values import parse_int
from curriculum_api.meetings.infrastructure.calendar_runtime import teams_meeting_base_path
from curriculum_api.meetings.application.meeting_option_composition import teams_online_meeting_from_join_url
from django.db import DatabaseError
from django.utils import timezone
from learner_api.models import LearnerProfile
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request


def coach_meeting_artifact_record(owner_email: str, event_key: str) -> CoachCalendarEvent | None:
    if event_key.startswith("imported-review:"):
        return fetch_calendar_event_records(owner_email, [event_key]).get(event_key)
    return CoachCalendarEvent.objects.filter(
        owner_email__iexact=owner_email,
        event_key=event_key,
    ).first()


def coach_meeting_graph_target(record: CoachCalendarEvent) -> tuple[str, dict | None]:
    """Return the Graph onlineMeeting path for a scheduled coach calendar event."""
    organizer = clean_text(record.graph_organizer_email) or clean_text(record.owner_email)
    join_url = clean_text(record.meeting_link)
    meeting_id = ""
    graph_event_id = clean_text(record.graph_event_id)

    # Some old rows only kept the Outlook web link as meeting_link. The calendar
    # event still knows its onlineMeeting, so ask Graph for the Teams join URL
    # before trying to resolve the onlineMeeting by joinWebUrl.
    if graph_event_id and (not join_url or "teams.microsoft" not in join_url.casefold()):
        from coach_api.reviews.infrastructure.outlook_occurrences import event_mailbox
        owner_key = urllib_parse.quote(event_mailbox(record, organizer), safe="")
        event_key = urllib_parse.quote(graph_event_id, safe="")
        event = microsoft_graph_request("GET", f"users/{owner_key}/events/{event_key}")
        online_meeting = event.get("onlineMeeting") or {}
        join_url = clean_text(online_meeting.get("joinUrl")) or join_url
        meeting_id = clean_text(online_meeting.get("id"))

    if not organizer or not join_url:
        return "", {
            "detail": "This event does not have a Teams meeting link yet.",
            "code": "coach_meeting_link_missing",
        }

    if not meeting_id:
        graph_meeting = teams_online_meeting_from_join_url(organizer, join_url)
        meeting_id = clean_text(graph_meeting.get("id"))

    if not meeting_id:
        return "", {
            "detail": (
                "The Teams meeting exists, but Microsoft Graph cannot resolve its online meeting ID yet. "
                "Check OnlineMeetings.Read.All and the application access policy for the meeting organizer."
            ),
            "code": "coach_online_meeting_unresolved",
        }

    return teams_meeting_base_path(organizer, meeting_id, join_url), None


def coach_meeting_record_learner(record: CoachCalendarEvent) -> LearnerProfile | None:
    from coach_api.review_sources import meeting_profile
    try:
        return meeting_profile(record)
    except DatabaseError:
        return None


def coach_meeting_expected_attendees(record: CoachCalendarEvent) -> list[dict]:
    """Business-level people expected in a coach meeting.

    The organizer is expected to host the meeting even though Microsoft Graph
    does not put them in the event's attendee list. Required attendees are then
    inferred from the same rules used when creating the Teams calendar event:
    learner for every coach meeting, and employer/line manager for PR.
    """

    expected: list[dict] = []
    seen: set[str] = set()
    source = clean_text(record.event_type).lower()
    organizer_email = clean_email(record.graph_organizer_email or record.owner_email)
    learner = None

    def add_expected(role: str, name_value: str, email_value: str) -> None:
        email = clean_email(email_value)
        name = clean_text(name_value)
        if not email and not name:
            return
        key = email or f"{role}:{normalize_person_name(name)}"
        if key in seen:
            return
        seen.add(key)
        expected.append(
            {
                "id": f"{role}:{key}",
                "role": role,
                "name": name or email,
                "displayName": name or email,
                "email": email,
                "required": True,
            }
        )

    add_expected("coach", clean_text(record.owner_name) or "Coach", organizer_email)

    learner_email = clean_email(record.learner_email)
    learner_name = clean_text(record.learner_name)
    if (source == "progress-review" and getattr(record, "learner_id", None)) or not learner_email or not learner_name:
        learner = coach_meeting_record_learner(record)
        if learner is not None:
            learner_email = learner_email or clean_email(getattr(learner, "email", None))
            learner_name = learner_name or clean_text(getattr(learner, "full_name", None))
    add_expected("learner", learner_name or "Learner", learner_email)

    if source == "progress-review":
        if learner is None:
            learner = coach_meeting_record_learner(record)
        if learner is not None:
            try:
                source_row = resolve_caseload_source_row(learner)
            except DatabaseError:
                source_row = None
            employer_attendee = learner_employer_attendee(
                learner,
                source_row,
            )
        else:
            employer_attendee = {}
        add_expected(
            "employer",
            clean_text(employer_attendee.get("name")) or "Employer",
            clean_email(employer_attendee.get("email")),
        )

    return expected


def build_coach_meeting_attendance_tracker(
    expected_attendees: list[dict],
    actual_records: list[dict],
    *,
    has_report: bool,
    review: bool = False,
) -> dict:
    from coach_api.review_attendance_policy import attended_seconds, qualifies

    tracker_rows = []
    matched_actual_indexes: set[int] = set()

    for expected in expected_attendees:
        matching_indexes = [
            index
            for index, record in enumerate(actual_records)
            if coach_attendance_record_matches_expected(record, expected)
        ]
        matched_actual_indexes.update(matching_indexes)
        matching_records = [actual_records[index] for index in matching_indexes]
        total_seconds = attended_seconds(matching_records) if review else sum(
            max(parse_int(record.get("totalAttendanceSeconds"), 0), 0)
            for record in matching_records
        )
        attended = bool(any(record.get("attended") for record in matching_records)
                        and (qualifies(total_seconds) if review else True))
        actual_display_name = next(
            (clean_text(record.get("displayName")) for record in matching_records if clean_text(record.get("displayName"))),
            "",
        )
        status = "attended" if attended else ("absent" if has_report else "pending")
        tracker_rows.append(
            {
                "id": clean_text(expected.get("id")) or coach_attendance_match_value(expected.get("email") or expected.get("displayName")),
                "role": clean_text(expected.get("role")) or "attendee",
                "name": clean_text(expected.get("displayName") or expected.get("name")),
                "displayName": clean_text(expected.get("displayName") or expected.get("name")),
                "email": clean_email(expected.get("email")),
                "expected": True,
                "required": bool(expected.get("required", True)),
                "attended": attended,
                "status": status,
                "totalAttendanceSeconds": total_seconds,
                "actualDisplayName": actual_display_name,
                "actualRecordIds": [
                    clean_text(record.get("id"))
                    for record in matching_records
                    if clean_text(record.get("id"))
                ],
                "reportIds": sorted(
                    {
                        clean_text(record.get("reportId"))
                        for record in matching_records
                        if clean_text(record.get("reportId"))
                    }
                ),
            }
        )

    extra_rows = []
    for index, record in enumerate(actual_records):
        if index in matched_actual_indexes or not record.get("attended"):
            continue
        email = clean_email(record.get("email"))
        display_name = clean_text(record.get("displayName")) or email or "Unknown attendee"
        extra_rows.append(
            {
                "id": clean_text(record.get("id")) or f"extra:{index + 1}",
                "role": clean_text(record.get("role")) or "attendee",
                "name": display_name,
                "displayName": display_name,
                "email": email,
                "expected": False,
                "required": False,
                "attended": True,
                "status": "extra",
                "totalAttendanceSeconds": max(parse_int(record.get("totalAttendanceSeconds"), 0), 0),
                "actualDisplayName": display_name,
                "actualRecordIds": [clean_text(record.get("id"))] if clean_text(record.get("id")) else [],
                "reportIds": [clean_text(record.get("reportId"))] if clean_text(record.get("reportId")) else [],
            }
        )

    expected_attended_count = sum(1 for row in tracker_rows if row["status"] == "attended")
    expected_absent_count = sum(1 for row in tracker_rows if row["status"] == "absent")
    expected_pending_count = sum(1 for row in tracker_rows if row["status"] == "pending")
    return {
        "tracker": tracker_rows + extra_rows,
        "extraAttendees": extra_rows,
        "expectedCount": len(expected_attendees),
        "expectedAttendedCount": expected_attended_count,
        "expectedAbsentCount": expected_absent_count,
        "expectedPendingCount": expected_pending_count,
        "extraCount": len(extra_rows),
    }


def fetch_coach_meeting_transcript_content(base: str, artifact_id: str, *, safe_diagnostics=False) -> dict:
    from coach_api.graph_read_budget import remaining_graph_read_budget
    if remaining_graph_read_budget() == 0:
        raise TimeoutError('Microsoft Graph read budget exhausted.')
    graph_settings = get_graph_settings()
    path = (
        f"{base}/transcripts/"
        f"{urllib_parse.quote(clean_text(artifact_id), safe='')}/content"
    )
    url = f'{graph_settings["base_url"].rstrip("/")}/{path}'
    request_headers = {
        "Authorization": f"Bearer {microsoft_graph_token()}",
        "Accept": "text/vtt",
    }
    graph_request = urllib_request.Request(url, headers=request_headers, method="GET")
    try:
        from curriculum_api.transcript_transport import open_transcript
        def open_with_budget(request, *, timeout):
            remaining = remaining_graph_read_budget()
            if remaining is not None and remaining <= 0:
                raise TimeoutError('Microsoft Graph read budget exhausted.')
            return urllib_request.urlopen(request, timeout=min(timeout, remaining) if remaining is not None else timeout)

        graph_response = open_transcript(open_with_budget, graph_request, timeout=45)
        content_type = graph_response.headers.get("Content-Type") or "text/vtt"
        content = graph_response.read()
        graph_response.close()
    except urllib_error.HTTPError as exc:
        if safe_diagnostics:
            logger.warning("APTEM resource refresh: transcript content unavailable (HTTP %s).", exc.code)
        else:
            detail = exc.read().decode("utf-8", errors="ignore")
            logger.warning("Unable to fetch coach Teams transcript content: %s %s", exc.code, detail)
        return {
            "transcript_vtt": "",
            "transcript_text": "",
            "transcript_content_type": "",
            "transcript_fetch_error": f"Microsoft Graph returned {exc.code} for transcript content.",
        }
    except urllib_error.URLError as exc:
        if safe_diagnostics:
            logger.warning("APTEM resource refresh: transcript content unavailable (network).")
        else:
            logger.warning("Unable to fetch coach Teams transcript content: %s", exc)
        return {
            "transcript_vtt": "",
            "transcript_text": "",
            "transcript_content_type": "",
            "transcript_fetch_error": "Microsoft Graph could not return the transcript content.",
        }

    transcript_vtt = content.decode("utf-8", errors="replace")
    return {
        "transcript_vtt": transcript_vtt,
        "transcript_text": coach_meeting_transcript_text(transcript_vtt),
        "transcript_content_type": clean_text(content_type),
        "transcript_fetched_at": timezone.now().isoformat(),
        "transcript_fetch_error": "",
    }


def fetch_coach_meeting_graph_snapshot(record: CoachCalendarEvent, *, target_error_handler=None,
                                     transcript_collection_fetcher=None,
                                     transcript_content_selector=None,
                                     attendance_response_validator=None,
                                     target_resolver=None,
                                     independent_resources=False,
                                     safe_diagnostics=False) -> tuple[dict | None, dict | None, int]:
    """Fetch Teams artifacts and attendance for a coach calendar event.

    The returned snapshot is the single source used by the UI endpoint and by
    the manual backfill command, so both paths persist the same attendance
    logic.
    """

    if not has_graph_credentials():
        return None, {"detail": "Microsoft Graph credentials are not configured."}, 503

    try:
        base, error_payload = (target_resolver or coach_meeting_graph_target)(record)
    except (RuntimeError, TimeoutError) as exc:
        if target_error_handler is not None:
            return target_error_handler(exc)
        if isinstance(exc, TimeoutError):
            raise
        logger.exception("Unable to resolve coach meeting artifact target.")
        return (
            None,
            {
                "detail": "Microsoft Graph could not resolve this Teams meeting.",
                "code": "coach_artifact_target_unavailable",
            },
            409,
        )
    if error_payload:
        return None, error_payload, 409

    artifacts = []
    attendance_reports = []
    errors = []
    resource_errors = {}
    transcript_collection_complete = False
    attendance_collection_complete = False
    attendance_collection_distinct = True
    resource_exceptions = (RuntimeError, TimeoutError) if independent_resources else (RuntimeError,)
    def fetch_failure(resource, exc):
        status = getattr(getattr(exc, '__cause__', None), 'code', None)
        if resource_errors.get(resource) != 'permission':
            resource_errors[resource] = 'permission' if status in {401, 403} else 'fetch'
    event_key = clean_text(record.event_key)
    def log_failure(resource):
        if safe_diagnostics or independent_resources:
            logger.warning("APTEM resource refresh: %s unavailable.", resource)
        else:
            logger.exception("Unable to load coach Teams %s for event_key=%s", resource, event_key)

    try:
        response = microsoft_graph_request("GET", f"{base}/attendanceReports")
        if attendance_response_validator is not None:
            attendance_response_validator(response)
            attendance_collection_complete = True
            report_ids = [row['id'] for row in response['value']]
            attendance_collection_distinct = len(report_ids) == len(set(report_ids))
        fetched_report_ids = set()
        for report in response.get("value") or []:
            if not isinstance(report, dict):
                continue
            report_id = clean_text(report.get("id"))
            if not report_id:
                continue
            if attendance_response_validator is not None:
                if report_id in fetched_report_ids:
                    continue
                fetched_report_ids.add(report_id)
            try:
                report_key = urllib_parse.quote(report_id, safe="")
                detail = microsoft_graph_request(
                    "GET",
                    f"{base}/attendanceReports/{report_key}?$expand=attendanceRecords",
                )
                if attendance_response_validator is not None:
                    attendance_response_validator(detail, report=report)
            except resource_exceptions as exc:
                attendance_collection_complete = False
                fetch_failure('attendance', exc)
                log_failure('attendance report detail')
                errors.append("Microsoft Graph could not return attendance details for this meeting.")
                continue
            attendance_reports.append(serialize_coach_meeting_attendance_report(report, detail))
    except resource_exceptions as exc:
        attendance_collection_complete = False
        fetch_failure('attendance', exc)
        log_failure('attendance reports')
        errors.append("Microsoft Graph could not return attendance reports for this meeting.")

    for artifact_type, endpoint in COACH_MEETING_ARTIFACT_ENDPOINTS.items():
        try:
            if artifact_type == 'transcript' and transcript_collection_fetcher is not None:
                response = transcript_collection_fetcher(f"{base}/{endpoint}")
            else:
                response = microsoft_graph_request("GET", f"{base}/{endpoint}")
            if independent_resources and artifact_type == 'recording':
                if (not isinstance(response, dict) or not isinstance(response.get('value'), list)
                        or any(not isinstance(row, dict) or not isinstance(row.get('id'), str)
                               or not row['id'].strip() for row in response['value'])):
                    raise RuntimeError('Incomplete recording metadata.')
                if response.get('@odata.nextLink'):
                    resource_errors[endpoint] = 'incomplete'
                    errors.append('Recording metadata is incomplete. Retry Check Session; saved resources have been kept.')
        except resource_exceptions as exc:
            fetch_failure(endpoint, exc)
            log_failure(endpoint)
            errors.append(f"Microsoft Graph could not return {endpoint} for this meeting.")
            continue
        if artifact_type == 'transcript' and attendance_response_validator is not None:
            rows = response.get('value')
            transcript_collection_complete = bool(isinstance(rows, list) and not response.get('@odata.nextLink')
                and all(isinstance(row, dict) and isinstance(row.get('id'), str) and row['id'].strip() for row in rows)
                and len({row['id'] for row in rows}) == len(rows))
        selected_transcript_ids = None
        if artifact_type == 'transcript' and transcript_content_selector is not None:
            metadata_rows = [serialize_coach_meeting_artifact('transcript', row)
                for row in response.get('value') or [] if isinstance(row, dict) and clean_text(row.get('id'))]
            selected_transcript_ids = set(transcript_content_selector(
                record, attendance_reports, metadata_rows))
        for artifact in response.get("value") or []:
            if isinstance(artifact, dict) and clean_text(artifact.get("id")):
                serialized_artifact = serialize_coach_meeting_artifact(artifact_type, artifact)
                if artifact_type == "transcript" and (selected_transcript_ids is None
                                                       or serialized_artifact['graph_artifact_id'] in selected_transcript_ids):
                    try:
                        transcript_content = fetch_coach_meeting_transcript_content(
                            base,
                            serialized_artifact["graph_artifact_id"],
                            **({'safe_diagnostics': True} if safe_diagnostics else {}),
                        )
                    except (RuntimeError, TimeoutError) as exc:
                        if not independent_resources:
                            raise
                        fetch_failure('transcripts', exc)
                        transcript_content = {'transcript_fetch_error': 'Microsoft could not return transcript content. Retry Check Session.'}
                    serialized_artifact.update(transcript_content)
                    if transcript_content.get("transcript_fetch_error"):
                        errors.append(transcript_content["transcript_fetch_error"])
                artifacts.append(serialized_artifact)

    expected_attendees = coach_meeting_expected_attendees(record)
    attendance_records = [
        attendance_record
        for report in attendance_reports
        for attendance_record in report["records"]
    ]
    attendance_tracker = build_coach_meeting_attendance_tracker(
        expected_attendees,
        attendance_records,
        has_report=bool(attendance_reports),
        review=is_review_event(record),
    )
    attendance = {
        "reports": attendance_reports,
        "records": attendance_records,
        "expectedAttendees": expected_attendees,
        "reportCount": len(attendance_reports),
        "attendedCount": sum(report["attendedCount"] for report in attendance_reports),
        "absentCount": sum(report["absentCount"] for report in attendance_reports),
        "participantCount": sum(report["totalParticipantCount"] for report in attendance_reports),
        **attendance_tracker,
    }
    snapshot = {
        "attendance": attendance,
        "artifacts": artifacts,
        "attendanceReports": attendance_reports,
        "attendanceTracker": attendance_tracker,
        "errors": errors,
        "partial": bool(errors),
        "resourceErrors": resource_errors,
    }
    if attendance_response_validator is not None:
        snapshot['attendanceCollectionComplete'] = attendance_collection_complete
        snapshot['attendanceCollectionDistinct'] = attendance_collection_distinct
        snapshot['transcriptCollectionComplete'] = transcript_collection_complete
    return snapshot, None, 207 if errors else 200
