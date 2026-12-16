"""Rescheduling a Progress Review refreshes its Teams invitation.

The reschedule PATCH used to send only subject/start/end, so Microsoft kept the
original attendee list and body: an employer the learner no longer had kept
receiving the updated invitation, with the old date printed in its details.
All Graph and database access is mocked; nothing here reaches Microsoft.
"""
from datetime import date, time
from unittest.mock import patch

from django.test import SimpleTestCase

from coach_api import views
from coach_api.models import CoachCalendarEvent
from coach_api.views import (
    PROGRESS_REVIEW_REFRESH_WARNING,
    merge_teams_join_block,
    public_graph_sync_warning,
    sync_calendar_event_to_graph,
)

JOIN_URL = "https://teams.microsoft.com/meet/123?p=abc"
TEAMS_BLOCK = (
    '<div style="width:100%"><span style="white-space:nowrap;color:#5F5F5F;opacity:.36;">'
    + "_" * 80
    + "</span></div><div><span>Microsoft Teams meeting</span> "
    f'<a href="{JOIN_URL}">Join the meeting now</a> Meeting ID: 316 158</div>'
)
OLD_BODY = (
    "<html><head></head><body><div>Progress Review Date 16 Dec 2026 "
    "Employer attendee old employer (old.employer@example.test)</div>"
    f"{TEAMS_BLOCK}</body></html>"
)


def attendee(email, name=None, kind="required"):
    return {"emailAddress": {"address": email, "name": name or email}, "type": kind,
            "status": {"response": "none"}}


def record(event_type="progress-review"):
    return CoachCalendarEvent(
        event_key="progress-review:42:1",
        owner_email="coach@example.test",
        owner_name="Coach",
        graph_organizer_email="coach@example.test",
        learner_name="Learner Test",
        learner_email="learner@example.test",
        event_type=event_type,
        scheduled_date=date(2026, 12, 18),
        scheduled_time=time(14, 0),
        duration_minutes=60,
        target_date=date(2026, 12, 16),
        graph_event_id="event-1",
        meeting_link=JOIN_URL,
    )


BASE_EVENT = {
    "source": "progress-review",
    "title": "Progress Review",
    "employerName": "New Employer",
    "employerEmail": "new.employer@example.test",
}


class ProgressReviewRescheduleTests(SimpleTestCase):
    def sync(self, graph_responses, *, event=None, base_event=BASE_EVENT, employer_emails=()):
        calls = []

        def graph(method, path, *, payload=None, extra_headers=None):
            calls.append((method, path, payload))
            if path.endswith('/events/event-1?$select=id') and extra_headers == {'Prefer': 'IdType="ImmutableId"'}:
                return {'id': 'stable-event-1'}
            response = graph_responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        with patch.object(views, "has_graph_credentials", return_value=True), \
                patch.object(views, "get_graph_settings", return_value={"timezone": "GMT Standard Time"}), \
                patch.object(views, "microsoft_graph_request", side_effect=graph), \
                patch.object(views, "apply_teams_meeting_options") as options, \
                patch.object(views.Employer.objects, "filter") as employers:
            employers.return_value.values_list.return_value = list(employer_emails)
            warning = sync_calendar_event_to_graph(event or record(), base_event)
        return warning, calls, options

    def patch_payload(self, calls):
        patches = [payload for method, _path, payload in calls if method == "PATCH"]
        self.assertEqual(len(patches), 1)
        return patches[0]

    def test_replaced_employer_is_removed_and_current_employer_invited(self):
        current = {
            "attendees": [
                attendee("learner@example.test"),
                attendee("old.employer@example.test", "old employer"),
                attendee("coach@example.test"),
                attendee("guest@example.test", "Added by coach", "optional"),
            ],
            "body": {"contentType": "html", "content": OLD_BODY},
        }
        review_record = record()
        warning, calls, options = self.sync(
            [current, {"id": "event-1", "onlineMeeting": {"joinUrl": JOIN_URL}}],
            event=review_record,
            employer_emails=["Old.Employer@example.test"],
        )

        self.assertEqual(warning, "")
        self.assertEqual(review_record.graph_immutable_event_id, 'stable-event-1')
        self.assertIn(('GET', 'users/coach%40example.test/events/event-1?$select=id', None), calls)
        self.assertEqual(calls[0][:2], ("GET", "users/coach%40example.test/events/event-1?$select=body,attendees"))
        payload = self.patch_payload(calls)
        self.assertEqual(calls[1][1], "users/coach%40example.test/events/event-1")
        self.assertEqual(
            [(a["emailAddress"]["address"], a["type"]) for a in payload["attendees"]],
            [
                ("learner@example.test", "required"),
                ("coach@example.test", "required"),
                ("guest@example.test", "optional"),
                ("new.employer@example.test", "required"),
            ],
        )
        self.assertTrue(all("status" not in a for a in payload["attendees"]))
        body = payload["body"]["content"]
        self.assertIn("18 Dec 2026", body)
        self.assertIn("14:00", body)
        self.assertIn("New Employer (new.employer@example.test)", body)
        self.assertNotIn("old.employer@example.test", body)
        self.assertNotIn("16 Dec 2026 Employer", body)
        # Microsoft's Teams join block is carried over intact, without the
        # surrounding document tags.
        self.assertIn(TEAMS_BLOCK, body)
        self.assertNotIn("</body>", body)
        # Same meeting: no new online meeting, no options re-sent.
        self.assertNotIn("isOnlineMeeting", payload)
        self.assertNotIn("transactionId", payload)
        options.assert_not_called()

    def test_current_employer_already_on_the_meeting_is_kept_once(self):
        current = {
            "attendees": [attendee("learner@example.test"), attendee("new.employer@example.test"),
                          attendee("coach@example.test")],
            "body": {"content": OLD_BODY},
        }
        _warning, calls, _options = self.sync(
            [current, {"id": "event-1", "onlineMeeting": {"joinUrl": JOIN_URL}}],
            employer_emails=["new.employer@example.test"],
        )

        emails = [a["emailAddress"]["address"] for a in self.patch_payload(calls)["attendees"]]
        self.assertEqual(emails, ["learner@example.test", "new.employer@example.test", "coach@example.test"])

    def test_refresh_failure_still_moves_the_meeting_and_reports_partial_result(self):
        warning, calls, _options = self.sync(
            [RuntimeError("Microsoft Graph request failed (503)"),
             {"id": "event-1", "onlineMeeting": {"joinUrl": JOIN_URL}}],
        )

        self.assertEqual(set(self.patch_payload(calls)), {"subject", "start", "end"})
        self.assertEqual(warning, PROGRESS_REVIEW_REFRESH_WARNING)
        self.assertEqual(public_graph_sync_warning(warning), PROGRESS_REVIEW_REFRESH_WARNING)

    def test_missing_attendee_list_is_not_treated_as_an_empty_meeting(self):
        warning, calls, _options = self.sync([{"body": {"content": OLD_BODY}},
                                              {"id": "event-1", "onlineMeeting": {"joinUrl": JOIN_URL}}])

        self.assertEqual(set(self.patch_payload(calls)), {"subject", "start", "end"})
        self.assertEqual(warning, PROGRESS_REVIEW_REFRESH_WARNING)

    def stored_record_sync(self, resolved_attendee):
        """A Progress Review projected from its stored booking carries no employer."""
        current = {
            "attendees": [attendee("learner@example.test"), attendee("old.employer@example.test"),
                          attendee("coach@example.test")],
            "body": {"content": OLD_BODY},
        }
        with patch.object(views.LearnerProfile.objects, "filter") as profiles, \
                patch.object(views, "resolve_caseload_source_row", return_value=object()), \
                patch.object(views, "learner_employer_attendee", return_value=resolved_attendee) as resolver:
            profiles.return_value.first.return_value = object()
            result = self.sync(
                [current, {"id": "event-1", "onlineMeeting": {"joinUrl": JOIN_URL}}],
                base_event={"source": "progress-review", "title": "Progress Review"},
                employer_emails=["old.employer@example.test"],
            )
        resolver.assert_called_once()
        return result

    def test_stored_record_review_resolves_the_learners_current_employer(self):
        warning, calls, _options = self.stored_record_sync(
            {"name": "New Employer", "email": "new.employer@example.test"},
        )

        self.assertEqual(warning, "")
        payload = self.patch_payload(calls)
        self.assertEqual(
            [a["emailAddress"]["address"] for a in payload["attendees"]],
            ["learner@example.test", "coach@example.test", "new.employer@example.test"],
        )
        self.assertIn("New Employer (new.employer@example.test)", payload["body"]["content"])

    def test_unknown_current_employer_does_not_remove_the_existing_one(self):
        warning, calls, _options = self.stored_record_sync({})

        self.assertEqual(warning, "")
        self.assertIn(
            "old.employer@example.test",
            [a["emailAddress"]["address"] for a in self.patch_payload(calls)["attendees"]],
        )

    def test_other_session_types_keep_the_time_only_reschedule(self):
        warning, calls, _options = self.sync(
            [{"id": "event-1", "onlineMeeting": {"joinUrl": JOIN_URL}}],
            event=record("catch-up"),
            base_event={"source": "catch-up", "title": "Catch-up"},
        )

        self.assertEqual(warning, "")
        self.assertEqual([method for method, _path, _payload in calls], ["PATCH"])
        self.assertEqual(set(self.patch_payload(calls)), {"subject", "start", "end"})


class MergeTeamsJoinBlockTests(SimpleTestCase):
    def test_body_without_microsoft_block_gets_the_join_link(self):
        body = merge_teams_join_block("<html><body>old</body></html>", "<div>new</div>", JOIN_URL)

        self.assertTrue(body.startswith("<div>new</div>"))
        self.assertIn(f'href="{JOIN_URL}"', body)
        self.assertNotIn("old", body)

    def test_no_block_and_no_link_leaves_the_new_card(self):
        self.assertEqual(merge_teams_join_block("", "<div>new</div>", ""), "<div>new</div>")
