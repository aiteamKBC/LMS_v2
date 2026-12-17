"""Timetable loading stays scoped while retaining live-session identities."""
from copy import deepcopy
from contextlib import ExitStack
from datetime import datetime, timezone
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from curriculum_api.views import scoped_curriculum_read

from . import views
from .review_sources import standalone_review_records


def training_row(module, group):
    return {
        "id": module, "module_name": "Example module", "status": "active",
        "Program": "Example programme", "Cohort_name": "Example cohort", "group_name": group,
        "start_date": "2099-01-05", "sessions_number": 2, "session_week_day": "Monday",
        "session_start_time": "09:00", "session_end_time": "10:00",
        "_meta": {"module_catalogue_id": module, "program_id": "programme-1", "cohort_id": "cohort-1", "group_id": group},
    }


class CoachCalendarProjectionTests(SimpleTestCase):
    def test_recording_recovery_stays_out_of_coach_events(self):
        recording = SimpleNamespace(event_key="absence-recording:example", event_type="recorded-recovery")
        meeting = SimpleNamespace(event_key="catch-up:example", event_type="catch-up")

        self.assertEqual(standalone_review_records([recording, meeting], [], set()), [meeting])

    def test_cached_dashboard_hides_recording_without_mutating_snapshot(self):
        from .services.dashboard.service import CoachDashboardService

        payload = {"meetings": {"events": [
            {"source": "recorded-recovery", "eventKey": "absence-recording:example"},
            {"source": "catch-up", "eventKey": "catch-up:example"},
        ]}}
        result = CoachDashboardService("coach@example.invalid").normalize_start_dates(payload)

        self.assertEqual(result["meetings"]["events"], [payload["meetings"]["events"][1]])
        self.assertEqual(len(payload["meetings"]["events"]), 2)

    def test_all_coaches_calendar_hides_recording_from_current_bookings(self):
        owner = "coach@example.invalid"
        recording = SimpleNamespace(event_key="absence-recording:example", event_type="recorded-recovery", owner_key=owner)
        meeting = SimpleNamespace(event_key="catch-up:example", event_type="catch-up", owner_key=owner,
                                  review_template_id=None, learner_profile_id=7)
        event = {"source": "catch-up", "ownerEmail": owner, "scheduledDate": "2099-01-05"}
        request = RequestFactory().get("/coach_api/coaches/calendar", {"start": "2099-01-05", "end": "2099-01-05"})
        with patch("coach_api.identities.coach_identities", return_value=[SimpleNamespace(email=owner, username="Coach")]), \
                patch("coach_api.services.dashboard.current.load_profiles", return_value=[]), \
                patch.object(views, "resolve_coach_review_events", return_value={"events": []}), \
                patch.object(views.CoachCalendarEvent.objects, "annotate") as bookings, \
                patch("coach_api.services.dashboard.calendar.live_events", return_value={}), \
                patch("coach_api.review_sources.enrich_imported_events", return_value=[]), \
                patch.object(views, "review_type_fields_by_template", return_value={}), \
                patch.object(views, "build_catchup_calendar_event", return_value=event) as build:
            bookings.return_value.filter.return_value.filter.return_value = [recording, meeting]
            response = unwrap(views.coach_directory_calendar)(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["calendars"][0]["events"], [event])
        build.assert_called_once()
        self.assertIs(build.call_args.args[0], meeting)


class ScopedLiveSessionLoadingTests(SimpleTestCase):
    def setUp(self):
        self.training = [training_row("module-a", "group-a"), training_row("module-b", "group-b")]
        self.weeks = [
            {"id": "archived", "module_catalogue_id": "module-a", "week_number": 0, "title": "Old", "library_state": "library"},
            {"id": "week-a1", "module_catalogue_id": "module-a", "week_number": 1, "title": "First week"},
            {"id": "week-a2", "module_catalogue_id": "module-a", "week_number": 2, "title": "Second week"},
            {"id": "week-b1", "module_catalogue_id": "module-b", "week_number": 1, "title": "Other group"},
            {"id": "week-b2", "module_catalogue_id": "module-b", "week_number": 2, "title": "Other group's second week"},
        ]
        self.components = [{"id": "component-" + row["id"], "type": "live_session", "week_id": row["id"],
                            "module_catalogue_id": row["module_catalogue_id"], "live_sessions_link": "https://example.invalid/component"}
                           for row in self.weeks if row["id"] != "archived"]
        self.series = [{"id": "series-a", "module_catalogue_id": "module-a", "status": "active", "join_url": "https://example.invalid/series"}]
        self.occurrences = [{"id": "occurrence-a", "live_session_id": "series-a", "session_number": 1,
                             "scheduled_start": datetime(2099, 1, 5, 9, tzinfo=timezone.utc),
                             "scheduled_end": datetime(2099, 1, 5, 10, tzinfo=timezone.utc),
                             "join_url": "https://example.invalid/occurrence"}]
        self.calls = []
        values = {
            "coach_has_live_session_access": True,
            "fetch_official_assigned_groups": [{"id": "group-a", "name": "group-a", "cohortId": "cohort-1", "programmeId": "programme-1"}],
            "get_program_config_rows": [],
            "authoring_modules_as_training_rows": self.training,
            "fetch_cohort_selected_holidays": [],
            "build_module_session_plan": {"warnings": [], "sessions": [
                {"date": "2099-01-05", "sessionNumber": 1}, {"date": "2099-01-12", "sessionNumber": 2},
            ]},
        }
        self.mocks = {}
        for name, value in values.items():
            patcher = patch.object(views, name, return_value=value)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)
        self.enterContext(patch("curriculum_api.delivery_calendar.read_module_calendar_context", side_effect=lambda rows: rows))
        self.enterContext(patch("curriculum_api.delivery_calendar.module_session_plan_for_count",
                                return_value=values["build_module_session_plan"]))
        patcher = patch.object(views, "authoring_fetch_all", side_effect=self.read_rows)
        self.read = patcher.start()
        self.addCleanup(patcher.stop)

    def read_rows(self, table, where_sql="", params=None, order_sql="", **kwargs):
        self.calls.append((table, where_sql, params, kwargs))
        self.assertFalse(kwargs["ensure_tables"])
        self.assertIn("ANY(%s)", where_sql, "Calendar child reads must be bounded")
        key = "live_session_id" if table == views.LIVE_SESSION_OCCURRENCES_TABLE else "module_catalogue_id"
        rows = {views.AUTHORING_WEEKS_TABLE: self.weeks, views.AUTHORING_COMPONENTS_TABLE: self.components,
                views.LIVE_SESSIONS_TABLE: self.series, views.LIVE_SESSION_OCCURRENCES_TABLE: self.occurrences}[table]
        allowed = params[-1]
        return [deepcopy(row) for row in rows if row[key] in allowed]

    def test_coach_reads_only_assigned_modules_and_retains_occurrence_and_join_link(self):
        # An active series exposes stored occurrences, not invented bookings.
        self.occurrences.append({**self.occurrences[0], "id": "occurrence-a2", "session_number": 2,
                                 "scheduled_start": datetime(2099, 1, 12, 9, tzinfo=timezone.utc),
                                 "scheduled_end": datetime(2099, 1, 12, 10, tzinfo=timezone.utc)})
        events = views.collect_live_session_events("coach@example.invalid", "Example Coach")
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["occurrenceId"], "occurrence-a")
        self.assertEqual(events[0]["meetingLink"], "https://example.invalid/occurrence")
        self.assertIn("First week", events[0]["title"])
        self.assertIn("Second week", events[1]["title"])
        self.assertEqual(events[0]["startsAt"], "2099-01-05T09:00:00+00:00")
        self.assertEqual(events[0]["ownerEmail"], "coach@example.invalid")
        self.assertEqual(len(self.calls), 4)
        for table, _, params, options in self.calls:
            self.assertEqual(params[-1], ["series-a"] if table == views.LIVE_SESSION_OCCURRENCES_TABLE else ["module-a"])
            if table == views.AUTHORING_WEEKS_TABLE:
                self.assertNotIn("content", options["columns"])
                self.assertIn("library_state", options["columns"])

    def test_learner_assigned_module_scope_and_shared_delivery_are_preserved(self):
        with patch("learner_api.calendar_shared_delivery.read_shared_calendar_slots", return_value={}) as shared:
            events = views.collect_live_session_events("", "", require_coach_access=False, learner_module_ids=["module-b"])
        self.assertEqual(len(events), 2)
        self.assertTrue(all(event["id"].startswith("live-session-module-b-") for event in events))
        self.mocks["fetch_official_assigned_groups"].assert_not_called()
        shared.assert_called_once()
        self.assertEqual(shared.call_args.args[0], ["module-b"])
        self.assertTrue(all(call[2][-1] == ["module-b"] for call in self.calls))
        self.assertNotIn(views.LIVE_SESSION_OCCURRENCES_TABLE, [call[0] for call in self.calls])

    def test_no_assigned_groups_or_modules_do_not_read_child_tables(self):
        self.mocks["fetch_official_assigned_groups"].return_value = []
        self.assertEqual(views.collect_live_session_events("coach@example.invalid", "Example Coach"), [])
        self.read.assert_not_called()
        self.assertEqual(views.collect_live_session_events("", "", require_coach_access=False, learner_module_ids=[]), [])
        self.read.assert_not_called()

    def test_other_coach_group_and_missing_series_keep_component_link(self):
        self.mocks["fetch_official_assigned_groups"].return_value = [{"id": "group-b"}]
        events = views.collect_live_session_events("other@example.invalid", "Other Coach")
        self.assertEqual(len(events), 2)
        self.assertTrue(all(event["id"].startswith("live-session-module-b-") for event in events))
        self.assertTrue(all(event["meetingLink"] == "https://example.invalid/component" for event in events))

    def test_learner_legacy_name_scope_still_selects_only_its_group(self):
        events = views.collect_live_session_events("", "", require_coach_access=False, learner_scope={
            "programme": "Example programme", "cohort": "Example cohort", "group": "group-b",
        })
        self.assertEqual(len(events), 2)
        self.assertTrue(all(event["id"].startswith("live-session-module-b-") for event in events))
        self.assertTrue(all(call[2][-1] == ["module-b"] for call in self.calls))

    def test_caller_without_coach_access_does_not_read_curriculum(self):
        self.mocks["coach_has_live_session_access"].return_value = False
        self.assertEqual(views.collect_live_session_events("other@example.invalid", "Other"), [])
        self.mocks["authoring_modules_as_training_rows"].assert_not_called()
        self.read.assert_not_called()


class TimetableEmployerLoadingTests(SimpleTestCase):
    def test_progress_review_contacts_use_one_scoped_employer_read(self):
        learners = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
        sources = {1: SimpleNamespace(employer_id=11), 2: SimpleNamespace(employer_id=11)}
        events = [{"learnerId": str(i), "source": "progress-review", "reviewSource": "aptem"} for i in (1, 2)]
        employer = SimpleNamespace(pk=11, full_name="Example Manager", email="manager@example.invalid")
        with patch.object(views, "resolve_effective_aptem_ids", return_value=({1: 101, 2: 102}, {})), \
                patch.object(views, "fetch_aptem_review_events", return_value=(events, {1, 2})), \
                patch.object(views, "resolve_caseload_source_row", side_effect=lambda learner, **kwargs: sources[learner.id]), \
                patch.object(views.Employer.objects, "filter") as employers:
            employers.return_value.only.return_value = [employer]
            result = views.resolve_coach_review_events("coach@example.invalid", "Example Coach", learners,
                                                      source_schedule_rows=({}, {}))
        employers.assert_called_once_with(pk__in={11})
        self.assertTrue(all(event["employerEmail"] == "manager@example.invalid" for event in result["events"]))
        self.assertTrue(all(event["employerName"] == "Example Manager" for event in result["events"]))

    def test_missing_employer_preserves_direct_contact_fallback_without_a_query(self):
        source = {"employer_id": 99, "manager_email": "manager@example.invalid", "manager_name": "Example Manager"}
        with patch.object(views.Employer.objects, "filter") as employers:
            attendee = views.learner_employer_attendee(SimpleNamespace(), source, employers_by_id={})
        employers.assert_not_called()
        self.assertEqual(attendee, {"name": "Example Manager", "email": "manager@example.invalid"})

    def test_attached_source_contact_is_included_when_schedule_source_is_missing(self):
        learner = SimpleNamespace(id=1, _caseload_source=SimpleNamespace(employer_id=11))
        employer = SimpleNamespace(pk=11, full_name="Example Manager", email="manager@example.invalid")
        event = {"learnerId": "1", "source": "progress-review", "reviewSource": "aptem"}
        with patch.object(views, "resolve_effective_aptem_ids", return_value=({1: 101}, {})), \
                patch.object(views, "fetch_aptem_review_events", return_value=([event], {1})), \
                patch.object(views.Employer.objects, "filter") as employers:
            employers.return_value.only.return_value = [employer]
            result = views.resolve_coach_review_events("coach@example.invalid", "Example Coach", [learner],
                                                      source_schedule_rows=({}, {}))
        employers.assert_called_once_with(pk__in={11})
        self.assertEqual(result["events"][0]["employerEmail"], "manager@example.invalid")


class TimetableRequestLoadingTests(SimpleTestCase):
    def test_withdrawn_learner_is_not_sent_to_review_generation(self):
        withdrawn = SimpleNamespace(id=1, programme_status="Withdrawn", coach_name="")
        active = SimpleNamespace(id=2, programme_status="Active", coach_name="")
        review_result = {
            "events": [], "sourceCounts": {}, "reviewGenerationIssues": [], "aptemProfileIds": set(),
        }
        with patch.object(views, "fetch_owner_active_learner_profiles", return_value=[]), \
                patch.object(views, "fetch_caseload_timetable_profiles", return_value=[withdrawn, active]), \
                patch.object(views, "fetch_standalone_event_records", return_value=[]), \
                patch.object(views, "build_learner_profile_map", return_value={}), \
                patch.object(views, "coach_staff_display_name", return_value="Coach"), \
                patch.object(views, "resolve_coach_review_events", return_value=review_result) as resolve:
            result = views.collect_generated_timetable(
                "coach@example.invalid", include_live_sessions=False, include_scheduler_queues=False,
            )
        self.assertEqual(resolve.call_args.args[2], [active])
        self.assertEqual(result["summary"]["sourceCounts"]["caseloadLearners"], 1)

    def test_repeated_curriculum_reads_are_reused_only_within_one_load(self):
        reads = []

        @scoped_curriculum_read
        def curriculum_name():
            reads.append(1)
            return str(len(reads))

        values = {
            "fetch_owner_active_learner_profiles": [],
            "fetch_caseload_timetable_profiles": [],
            "fetch_standalone_event_records": [],
            "collect_live_session_events": [],
            "resolve_coach_review_events": {
                "events": [], "sourceCounts": {}, "reviewGenerationIssues": [], "aptemProfileIds": set(),
            },
        }
        with ExitStack() as stack:
            for name, value in values.items():
                stack.enter_context(patch.object(views, name, return_value=value))
            stack.enter_context(patch.object(views, "coach_staff_display_name",
                                            side_effect=lambda email: curriculum_name() + ":" + curriculum_name()))
            first = views.collect_generated_timetable("first@example.invalid")
            second = views.collect_generated_timetable("second@example.invalid")
        self.assertEqual(first["owner_name"], "1:1")
        self.assertEqual(second["owner_name"], "2:2")
        self.assertEqual(len(reads), 2)

    def test_coach_and_admin_view_as_load_the_selected_coach_but_other_coaches_are_refused(self):
        coach = SimpleNamespace(id=1, pk=1, email="coach@example.invalid", access="coach", access_extra=[], username="Coach")
        admin = SimpleNamespace(id=2, pk=2, email="admin@example.invalid", access="super-admin", access_extra=[], username="Admin")
        for staff, query, expected in (
            (coach, {}, 200),
            (admin, {"viewAsCoach": coach.email}, 200),
            (coach, {"viewAsCoach": "other@example.invalid"}, 403),
        ):
            with self.subTest(access=staff.access, query=query):
                request = RequestFactory().get("/coach_api/coach/timetable", query)
                request.login_account = SimpleNamespace(role="staff", subject_type="staff", subject_id=staff.id)
                payload = {"owner_name": "Coach", "events": [], "summary": {}}
                with patch("coach_api.identities.coach_identities", return_value=[coach]), \
                        patch("coach_api.auth._find_canonical_coach", return_value=coach), \
                        patch("login.permissions.authenticate_request", return_value=request.login_account), \
                        patch("coach_api.auth.StaffUser.objects.filter") as staff_query, \
                        patch("coach_api.auth._find_coach_staff", return_value=coach), \
                        patch("learner_api.catchup_outcomes.sync_catchup_outcomes"), \
                        patch.object(views, "collect_generated_timetable", return_value=payload) as collect:
                    staff_query.return_value.only.return_value.first.return_value = staff
                    response = views.coach_timetable(request)
                self.assertEqual(response.status_code, expected)
                if expected == 200:
                    self.assertEqual(collect.call_args.args[0], coach.email)
                    self.assertEqual(json.loads(response.content)["owner"]["email"], coach.email)
                else:
                    collect.assert_not_called()
