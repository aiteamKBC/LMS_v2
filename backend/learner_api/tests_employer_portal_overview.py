"""The employer portal's learner-dashboard reads and all-documents list.

GET /learner_api/employer-portal/<employer_id>/learner/<kind>/<id>/overview/<part>/
GET /learner_api/employer-portal/<employer_id>/documents/

Database-free: the employer, learners, dashboard readers and signing rows are
stubbed, so these pin the endpoints' own decisions — who may read, which
learners, and what is removed before a payload reaches an employer.
"""
import json
from types import SimpleNamespace
from unittest import mock

from django.test import RequestFactory, SimpleTestCase

from learner_api import employer_portal


class _Missing(Exception):
    pass


def _model(learner):
    def get(pk):
        if learner is None or str(pk) != str(learner.pk):
            raise _Missing()
        return learner

    return SimpleNamespace(DoesNotExist=_Missing, all_learners=SimpleNamespace(get=get))


class EmployerPortalOverviewTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.account = SimpleNamespace(role="employer", subject_id=9)
        self.learner = SimpleNamespace(pk=101, employer_id=9)
        patches = [
            mock.patch("login.permissions.authenticate_request", side_effect=lambda request: self.account),
            mock.patch.object(employer_portal, "_employer_or_404", return_value=(SimpleNamespace(pk=9), None)),
            mock.patch.object(employer_portal, "SOURCE_MODELS", {"commercial": _model(self.learner)}),
            mock.patch("learner_api.employer_learning.canonical_learning.require_profile", return_value={'id': 55, 'enrolment_id': 101}),
            mock.patch("learner_api.employer_learning.learner_profile_for_source", return_value=SimpleNamespace(pk=55, enrolment_id=101, cohort_id=None)),
            mock.patch("learner_api.learning_plan.install_canonical_training_plan_module_ids", return_value=[]),
            mock.patch("learner_api.employer_learning.connections", {"enrolment": SimpleNamespace(cursor=lambda: _Cursor([], []))}),
            mock.patch("curriculum_api.views.cohort_selected_holidays_by_cohort", return_value={}),
            mock.patch("curriculum_api.catalogue.infrastructure.cohort_calendar_composition.cohort_selected_holidays_by_cohort", return_value={}),
            mock.patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "1"}),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def get(self, part, employer_id=9, learner_id=101, method="get"):
        request = getattr(self.factory, method)(f"/overview/{part}/")
        return employer_portal.employer_portal_learner_overview(
            request, employer_id=employer_id, kind="commercial", learner_id=learner_id, part=part,
        )

    def test_schedule_is_served_without_meeting_or_booking_links(self):
        payload = {
            "modules": [{"id": "m1"}],
            "sessions": [{"id": "s1", "joinUrl": "https://teams.example/join", "start": "2026-09-04T08:00:00Z"}],
            "reviews": [{"eventKey": "e1", "meetingLink": "https://teams.example/review", "status": "scheduled"}],
            "coach": {"name": "Coach", "bookingUrl": "https://book.example/coach"},
        }
        with mock.patch("learner_api.training_plan_dashboard.read_dashboard", return_value=payload) as read:
            response = self.get("schedule")
        self.assertEqual(response.status_code, 200)
        read.assert_called_once_with(self.learner, section="overview")
        body = json.loads(response.content)
        self.assertEqual(body["modules"], [{"id": "m1"}])
        self.assertEqual(body["sessions"], [{"id": "s1", "joinUrl": None, "start": "2026-09-04T08:00:00Z"}])
        self.assertEqual(body["reviews"], [{"eventKey": "e1", "meetingLink": None, "status": "scheduled"}])
        self.assertEqual(body["coach"], {"name": "Coach", "bookingUrl": None})
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_unverified_attendance_is_explicit_and_keeps_employer_ownership(self):
        from learner_api.live_attendance_reporting import AttendanceHistoryUnavailable
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), mock.patch.object(employer_portal, 'SOURCE_MODELS', {kind: _model(self.learner)}), \
                    mock.patch('learner_api.employer_attendance.read_attendance',
                               side_effect=AttendanceHistoryUnavailable('History requires review')) as read:
                response = employer_portal.employer_portal_learner_overview(
                    self.factory.get('/overview/attendance/'), employer_id=9,
                    kind=kind, learner_id=101, part='attendance')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(json.loads(response.content), {
                    'attendance': None, 'attendanceUnavailable': 'delivery-history'})
                self.assertEqual(response['Cache-Control'], 'private, no-store')
                read.assert_called_once_with(self.learner, kind)
                read.reset_mock()
                self.learner.employer_id = 10
                try:
                    denied = employer_portal.employer_portal_learner_overview(
                        self.factory.get('/overview/attendance/'), employer_id=9,
                        kind=kind, learner_id=101, part='attendance')
                    self.assertEqual(denied.status_code, 403)
                    read.assert_not_called()
                finally:
                    self.learner.employer_id = 9

    def test_week_and_contract_use_the_learner_readers(self):
        with mock.patch("learner_api.overview_week.read_week", return_value={"weekStart": "2026-09-21"}) as week:
            self.assertEqual(json.loads(self.get("week").content), {"weekStart": "2026-09-21"})
        week.assert_called_once_with(self.learner, dashboard_kind="commercial")
        with mock.patch("learner_api.training_plan_dashboard.read_dashboard", return_value={"months": {}}) as read:
            self.assertEqual(json.loads(self.get("contract").content), {"months": {}})
        read.assert_called_once_with(self.learner, section="contract")

    def test_hours_returns_monthly_totals_only(self):
        summary = {
            "learner": {"id": 101, "aptem_id": 55, "name": "Learner", "coach_name": "Coach", "planned_end_date": "2027-07-31"},
            "months": [{"month": "2026-08", "source": "lms", "training_plan_target": 10, "not_accepted_hours": 1,
                        "actual_hours": 7, "student_signature": {"name": "x"}, "row_count": 4}],
            "training_plan_totals": {"accepted_hours": 7, "planned_hours": 120},
        }
        with mock.patch("old_otjh.service.resolve_record", return_value={"id": 101}), \
                mock.patch("learner_api.monthly_log_sources.profile", return_value={}), \
                mock.patch("learner_api.monthly_logs.summary_data", return_value=summary) as summary_data:
            response = self.get("hours")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(summary_data.call_args.args[0]["_view_as"])
        self.assertEqual(json.loads(response.content), {
            "learner": {"aptem_id": 55, "planned_end_date": "2027-07-31"},
            "months": [{"month": "2026-08", "source": "lms", "training_plan_target": 10,
                        "not_accepted_hours": 1, "actual_hours": 7}],
            "training_plan_totals": {"accepted_hours": 7, "planned_hours": 120},
        })

    def test_another_employers_learner_is_refused(self):
        self.learner.employer_id = 10
        with mock.patch("learner_api.training_plan_dashboard.read_dashboard") as read:
            response = self.get("schedule")
        self.assertEqual(response.status_code, 403)
        read.assert_not_called()

    def test_an_employer_cannot_name_another_employer(self):
        with mock.patch("learner_api.training_plan_dashboard.read_dashboard") as read:
            response = self.get("schedule", employer_id=8)
        self.assertEqual(response.status_code, 404)
        read.assert_not_called()

    def test_learners_are_refused(self):
        self.account = SimpleNamespace(role="learner", subject_id=101)
        self.assertEqual(self.get("schedule").status_code, 403)

    def test_staff_may_read_any_employers_learner(self):
        self.account = SimpleNamespace(role="staff", subject_id=None)
        with mock.patch("learner_api.overview_week.read_week", return_value={}):
            self.assertEqual(self.get("week", employer_id=9).status_code, 200)

    def test_unknown_part_missing_learner_and_writes_are_rejected(self):
        self.assertEqual(self.get("detail").status_code, 404)
        self.assertEqual(self.get("week", learner_id=999).status_code, 404)
        self.assertEqual(self.get("week", method="post").status_code, 405)

    def progress_reviews(self, method="get", employer_id=9, learner_id=101, kind="commercial", summary_month=None, **parts):
        path = "/progress-reviews/" + (f"?summary_month={summary_month}" if summary_month else "")
        request = getattr(self.factory, method)(path)
        return employer_portal.employer_portal_progress_reviews(
            request, employer_id=employer_id, kind=kind, learner_id=learner_id, **parts,
        )

    def test_monthly_progress_review_summary_uses_month_projection_and_omits_details(self):
        events = [
            {"id": "open", "eventKey": "open", "source": "progress-review", "importedReviewType": "Progress Review",
             "title": "Progress Review", "status": "scheduled", "scheduledDate": "2026-10-26", "sequence": 1,
             "meetingLink": "https://example.invalid/meeting", "importedReview": {"sections": [{"answer": "private"}]}},
            {"id": "closed", "eventKey": "closed", "source": "progress-review", "importedReviewType": "Progress Review",
             "title": "Progress Review", "status": "completed", "targetDate": "2026-10-18", "sequence": 2},
            {"id": "gateway", "eventKey": "gateway", "source": "review", "importedReviewType": "Gateway Review",
             "title": "Gateway Review", "status": "scheduled", "targetDate": "2026-10-29", "sequence": 3},
            {"id": "support", "eventKey": "support", "source": "review", "importedReviewType": "Personal Support Plan",
             "title": "Support plan", "status": "scheduled", "targetDate": "2026-10-18", "sequence": 3},
        ]
        with mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=events) as source:
            response = self.progress_reviews(summary_month="2026-10")

        source.assert_called_once_with(self.learner, mock.ANY, month="2026-10")
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual([event["eventKey"] for event in payload["events"]], ["open", "closed", "gateway"])
        self.assertNotIn("definitions", payload)
        self.assertNotIn("meetingLink", payload["events"][0])
        self.assertNotIn("importedReview", payload["events"][0])
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_monthly_progress_review_summary_rejects_invalid_month(self):
        with mock.patch("learner_api.calendar.coaching_events_for_learner") as source:
            response = self.progress_reviews(summary_month="2026-13")
        self.assertEqual(response.status_code, 400)
        source.assert_not_called()

    def test_progress_reviews_filter_imported_types_for_both_learner_kinds(self):
        types = ["Progress Review", "Progress Review (+ Skills Radar)", " progress REVIEW ",
                 "Gateway Review", "Personal Support Plan", "Monthly Coaching Meeting", "Other Review"]
        events = [{"id": f"imported-review:{index}", "eventKey": f"imported-review:{index}",
                   "source": "progress-review", "importedReviewType": review_type,
                   "title": "Progress Review", "sequence": index}
                  for index, review_type in enumerate(types)]
        original = json.loads(json.dumps(events))
        for kind in ("commercial", "apprenticeship"):
            with self.subTest(kind=kind), \
                    mock.patch.object(employer_portal, "SOURCE_MODELS", {kind: _model(self.learner)}), \
                    mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                    mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=events):
                response = self.progress_reviews(kind=kind)
            self.assertEqual(response.status_code, 200)
            payload = json.loads(response.content)
            self.assertEqual([row["eventKey"] for row in payload["events"]],
                             ["imported-review:0", "imported-review:1", "imported-review:2", "imported-review:3"])
            self.assertEqual(payload["definitions"], {})
        self.assertEqual(events, original)

    def test_other_imported_reviews_are_unavailable_in_progress_review_details_and_pdfs(self):
        for review_type in ("Personal Support Plan", "Other Review"):
            for code in (None, "progress_review"):
                event = {"id": "imported-review:88", "eventKey": "imported-review:88",
                         "source": "progress-review", "importedReviewType": review_type,
                         "reviewTypeCode": code}
                with self.subTest(review_type=review_type, code=code), \
                        mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                        mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=[event]):
                    for parts in ({}, {"event_key": event["eventKey"]}, {"event_key": event["id"], "as_pdf": True}):
                        response = self.progress_reviews(**parts)
                        if parts:
                            self.assertEqual(response.status_code, 404)
                        else:
                            self.assertEqual(json.loads(response.content), {"events": [], "definitions": {}})

    def test_native_gateway_list_detail_and_pdf_preserve_identity_and_employer_visibility(self):
        from copy import deepcopy
        from django.http import HttpResponse
        for kind in ("commercial", "apprenticeship"):
            for code in ("gateway", "gateway_review"):
                event = {"id": "gateway-event", "eventKey": "gateway-event", "source": "review",
                         "reviewTypeCode": code, "reviewInstanceId": "gateway-instance", "title": "Gateway Review"}
                original = deepcopy(event)
                definition = {"instance": {"id": "gateway-instance", "status": "awaiting-signature"},
                              "template": {"visibleTo": {"employer": True}, "reviewTypeCode": code},
                              "signatures": {"employer": {"required": True, "signed": False}}}
                with self.subTest(kind=kind, code=code), \
                        mock.patch.object(employer_portal, "SOURCE_MODELS", {kind: _model(self.learner)}), \
                        mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                        mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=[event]), \
                        mock.patch.object(employer_portal.review_infrastructure_instance_rows, "get_review_instance", return_value={"id": "gateway-instance", "learner_id": 55}), \
                        mock.patch.object(employer_portal.review_application_instance_definitions, "review_instance_form_definition", return_value=definition), \
                        mock.patch('curriculum_api.review_management.application.pdf_export.learner_information', return_value={}), \
                        mock.patch('curriculum_api.review_management.api.pdf_responses.mcm_pdf_response', return_value=HttpResponse(b"%PDF-saved-gateway")), \
                        mock.patch("curriculum_api.review_management.application.instance_creation.ensure_review_instance") as create:
                    listed = json.loads(self.progress_reviews(kind=kind).content)
                    self.assertEqual([row["eventKey"] for row in listed["events"]], [event["eventKey"]])
                    self.assertTrue(listed["events"][0]["employerSignatureRequired"])
                    detail = self.progress_reviews(kind=kind, event_key=event["eventKey"])
                    self.assertEqual(json.loads(detail.content)["definition"], definition)
                    self.assertEqual(self.progress_reviews(kind=kind, event_key=event["eventKey"], as_pdf=True).content, b"%PDF-saved-gateway")
                    definition["template"]["visibleTo"]["employer"] = False
                    self.assertEqual(json.loads(self.progress_reviews(kind=kind).content)["events"], [])
                    self.assertEqual(self.progress_reviews(kind=kind, event_key=event["eventKey"]).status_code, 404)
                    create.assert_not_called()
                self.assertEqual(event, original)

    def test_gateway_access_cannot_bypass_employer_learner_or_role_ownership(self):
        with mock.patch("learner_api.calendar.coaching_events_for_learner") as read:
            self.assertEqual(self.progress_reviews(employer_id=10, event_key="gateway-event").status_code, 404)
            self.learner.employer_id = 10
            self.assertEqual(self.progress_reviews(event_key="gateway-event").status_code, 403)
            self.learner.employer_id = 9
            self.account = SimpleNamespace(role="learner", subject_id=101)
            self.assertEqual(self.progress_reviews(event_key="gateway-event").status_code, 403)
            read.assert_not_called()

    def test_migrated_gateway_requires_the_existing_employer_signing_role(self):
        event = {"id": "imported-review:gateway", "eventKey": "imported-review:gateway",
                 "source": "progress-review", "importedReviewType": " Gateway REVIEW ",
                 "migratedForm": True, "title": "Gateway Review"}
        overlay = SimpleNamespace(pk=1)
        for required in (True, False):
            with self.subTest(required=required), \
                    mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                    mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=[event]), \
                    mock.patch.object(employer_portal.ImportedReviewInstance.objects, "filter") as overlays, \
                    mock.patch.object(employer_portal, "signature_states", return_value={"employer": {"required": required, "signed": False}}):
                overlays.return_value.first.return_value = overlay
                response = self.progress_reviews(event_key=event["eventKey"])
                self.assertEqual(response.status_code, 200 if required else 404)
                if required:
                    self.assertTrue(json.loads(response.content)["event"]["employerSignatureRequired"])
                overlays.assert_called_once_with(event_key=event["eventKey"], learner_profile_id=55)

    def test_scheduled_progress_review_link_is_shared_for_owned_native_and_aptem_reviews(self):
        for kind in ("commercial", "apprenticeship"):
            for review_type in ("native", "Progress Review", "Progress Review (+ Skills Radar)"):
                event = {"id": "scheduled-pr", "eventKey": "scheduled-pr", "source": "progress-review",
                         "status": "scheduled", "scheduledDate": "2026-10-26", "sequence": 1,
                         "meetingLink": "https://teams.microsoft.com/meet/synthetic"}
                if review_type == "native":
                    event.update(reviewInstanceId="instance-a", reviewTypeCode="progress_review")
                else:
                    event.update(importedReviewType=review_type, calendarEventKey="booked-pr",
                                 importedReview={"type": review_type, "status": "Not Scheduled", "completedDate": None})
                definition = {"instance": {"id": "instance-a", "status": "in-progress"}, "signatures": {}}
                with self.subTest(kind=kind, review_type=review_type), \
                        mock.patch.object(employer_portal, "SOURCE_MODELS", {kind: _model(self.learner)}), \
                        mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                        mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=[event]), \
                        mock.patch.object(employer_portal, "_employer_progress_definition", return_value=definition):
                    rows = json.loads(self.progress_reviews(kind=kind).content)["events"]
                    detail = json.loads(self.progress_reviews(kind=kind, event_key=event["eventKey"]).content)
                    self.assertEqual(rows[0]["meetingLink"], event["meetingLink"])
                    self.assertEqual(detail["event"]["meetingLink"], event["meetingLink"])

    def test_unscheduled_terminal_and_unverified_reviews_do_not_expose_a_join_link(self):
        base = {"id": "imported-review:88", "eventKey": "imported-review:88", "source": "progress-review",
                "importedReviewType": "Progress Review", "status": "scheduled", "scheduledDate": "2026-10-26",
                "calendarEventKey": "booked-pr", "meetingLink": "https://teams.microsoft.com/meet/synthetic",
                "importedReview": {"type": "Progress Review", "completedDate": None}}
        cases = [{"status": status} for status in ("not-scheduled", "completed", "awaiting-signature", "cancelled")]
        cases += [{"bookingStatus": "cancelled"}, {"scheduledDate": None}, {"calendarEventKey": None},
                  {"importedReview": {"completedDate": "2026-10-25"}}, {"meetingLink": "", "syncState": "failed"}]
        for values in cases:
            with self.subTest(values=values), \
                    mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                    mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=[{**base, **values}]):
                response = self.progress_reviews(event_key=base["eventKey"])
                self.assertEqual(response.status_code, 200)
                self.assertEqual(json.loads(response.content)["event"]["meetingLink"], "")

    def test_progress_reviews_use_the_learner_source_and_employer_template_visibility(self):
        events = [
            {"id": "owned", "eventKey": "owned", "source": "progress-review", "reviewTypeCode": "progress_review", "reviewInstanceId": "instance-a", "sequence": 1, "meetingLink": "https://teams.example/join"},
            {"id": "hidden", "eventKey": "hidden", "source": "progress-review", "reviewTypeCode": "progress_review", "reviewTemplateId": "hidden-template"},
            {"id": "future", "eventKey": "future", "source": "progress-review", "reviewTypeCode": "progress_review", "reviewTemplateId": "visible-template", "sequence": 2},
            {"id": "mcm", "eventKey": "mcm", "source": "mcr", "reviewTypeCode": "mcm"},
            {"id": "gateway", "eventKey": "gateway", "source": "progress-review", "reviewTypeCode": "gateway", "reviewTemplateId": "gateway-template"},
            {"id": "support", "eventKey": "support", "source": "progress-review", "reviewTypeCode": "personal_support_plan", "reviewTemplateId": "support-template"},
            {"id": "untyped", "eventKey": "untyped", "source": "progress-review", "reviewTemplateId": "untyped-template"},
            {"id": "archived", "eventKey": "archived", "source": "progress-review", "importedReview": {"id": "88", "sections": []}},
        ]
        profile = SimpleNamespace(pk=55)
        definition = {"instance": {"id": "instance-a", "status": "awaiting-signature"},
                      "template": {"visibleTo": {"employer": True}}, "signatures": {"employer": {"required": True, "signed": False}}}
        def snapshot(template):
            return {"visibleTo": {"employer": template["id"] == "visible-template"}, "sections": [], "signatures": {"employer": False}}
        with mock.patch("learner_api.calendar._calendar_profile", return_value=profile), \
                mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=events) as source, \
                mock.patch.object(employer_portal.review_infrastructure_instance_rows, "get_review_instance", return_value={"id": "instance-a", "learner_id": 55}), \
                mock.patch.object(employer_portal.review_infrastructure_instance_rows, "find_review_instance", return_value=None), \
                mock.patch.object(employer_portal.review_application_instance_definitions, "review_instance_form_definition", return_value=definition), \
                mock.patch('curriculum_api.review_management.infrastructure.template_rows.get_review_template_row', side_effect=lambda template_id, **kwargs: {"id": template_id}), \
                mock.patch.object(employer_portal.review_application_instance_definitions, "build_definition_snapshot", side_effect=snapshot):
            response = self.progress_reviews()
        source.assert_called_once_with(self.learner, profile)
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual({event["eventKey"] for event in payload["events"]}, {"owned", "future", "archived"})
        owned = next(event for event in payload["events"] if event["eventKey"] == "owned")
        self.assertFalse(owned["employerSigned"])
        self.assertTrue(owned["employerSignatureRequired"])
        self.assertEqual(owned["meetingLink"], "")
        self.assertEqual(owned["status"], "awaiting-signature")
        self.assertIsNone(payload["definitions"]["future"]["instance"])
        self.assertFalse(payload["definitions"]["future"]["signatures"]["employer"]["required"])
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_progress_review_detail_rejects_another_instance_even_when_source_ids_collide(self):
        event = {"id": "other", "eventKey": "other", "reviewTypeCode": "progress_review", "reviewInstanceId": "instance-b"}
        with mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=[event]), \
                mock.patch.object(employer_portal.review_infrastructure_instance_rows, "get_review_instance", return_value={"id": "instance-b", "learner_id": 101}), \
                mock.patch.object(employer_portal.review_application_instance_definitions, "review_instance_form_definition") as render:
            response = self.progress_reviews(event_key="other")
        self.assertEqual(response.status_code, 404)
        render.assert_not_called()

    def test_progress_review_history_and_download_use_the_owned_event_only(self):
        event = {"id": "archived", "eventKey": "archived", "source": "progress-review", "importedReview": {"id": "88", "sections": []}}
        with mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=[event]), \
                mock.patch('curriculum_api.review_management.application.pdf_export.learner_information', return_value={}), \
                mock.patch("learner_api.aptem_review_pdf.original_review_pdf", return_value=b"%PDF-saved-original"):
            detail = self.progress_reviews(event_key="archived")
            pdf = self.progress_reviews(event_key="archived", as_pdf=True)
            denied = self.progress_reviews(event_key="another-learners-review", as_pdf=True)
        self.assertEqual(json.loads(detail.content)["event"]["importedReview"]["id"], "88")
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.content, b"%PDF-saved-original")
        self.assertEqual(denied.status_code, 404)

    def test_progress_review_ownership_permissions_and_read_only_guard(self):
        with mock.patch("learner_api.calendar.coaching_events_for_learner") as read:
            self.assertEqual(self.progress_reviews(method="post").status_code, 405)
            self.assertEqual(self.progress_reviews(employer_id=8).status_code, 404)
            self.assertEqual(self.progress_reviews(learner_id=999).status_code, 404)
            self.learner.employer_id = 10
            self.assertEqual(self.progress_reviews().status_code, 403)
            self.learner.employer_id = 9
            self.account = SimpleNamespace(role="learner", subject_id=101)
            self.assertEqual(self.progress_reviews().status_code, 403)
            read.assert_not_called()

    def test_progress_review_migrated_signatures_are_scoped_to_the_resolved_profile(self):
        event = {"id": "imported-review:88", "eventKey": "imported-review:88", "source": "progress-review",
                 "reviewTypeCode": "progress_review", "migratedForm": True}
        with mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=[event]), \
                mock.patch.object(employer_portal.ImportedReviewInstance.objects, "filter") as lookup, \
                mock.patch.object(employer_portal, "signature_states", return_value={"employer": {"signed": True, "required": True}}):
            lookup.return_value.first.return_value = SimpleNamespace(event_key=event["eventKey"])
            response = self.progress_reviews()
        lookup.assert_called_once_with(event_key="imported-review:88", learner_profile_id=55)
        row = json.loads(response.content)["events"][0]
        self.assertTrue(row["employerSigned"])
        self.assertTrue(row["employerSignatureRequired"])

    def test_migrated_mcm_and_psp_are_available_only_if_employer_required(self):
        event = {"id": "imported-review:mcm", "eventKey": "imported-review:mcm", "source": "mcr",
                 "importedReviewType": "Monthly Coaching Meeting", "migratedForm": True,
                 "meetingLink": "https://example.invalid/meeting"}
        for kind, family in ((kind, family) for kind in ("commercial", "apprenticeship") for family in ("MCM", "PSP")):
            event.update(source="mcr" if family == "MCM" else "progress-review",
                         importedReviewType="Monthly Coaching Meeting" if family == "MCM" else "Personal Support Plan")
            for required in (True, False):
                with self.subTest(kind=kind, family=family, required=required), \
                        mock.patch.object(employer_portal, "SOURCE_MODELS", {kind: _model(self.learner)}), \
                        mock.patch("learner_api.calendar._calendar_profile", return_value=SimpleNamespace(pk=55)), \
                        mock.patch("learner_api.calendar.coaching_events_for_learner", return_value=[event]), \
                        mock.patch.object(employer_portal.ImportedReviewInstance.objects, "filter") as lookup, \
                        mock.patch.object(employer_portal, "signature_states", return_value={"employer": {"signed": False, "required": required}}):
                    lookup.return_value.first.return_value = SimpleNamespace(event_key=event["eventKey"],
                        template_snapshot={"templateSource": {"family": family}})
                    response = self.progress_reviews(kind=kind)
                    rows = json.loads(response.content)["events"]
                    self.assertEqual(len(rows), int(required))
                    if required:
                        self.assertEqual(rows[0]["meetingLink"], "")
                    detail = self.progress_reviews(kind=kind, event_key=event["eventKey"])
                    self.assertEqual(detail.status_code, 200 if required else 404)
                    lookup.assert_called_with(event_key=event["eventKey"], learner_profile_id=55)

    def logs(self, method="get", employer_id=9, learner_id=101, **parts):
        request = getattr(self.factory, method)("/monthly-logs/")
        return employer_portal.employer_portal_monthly_logs(
            request, employer_id=employer_id, kind="commercial", learner_id=learner_id, **parts,
        )

    def test_monthly_logs_share_the_learner_sources_and_are_read_only(self):
        from learner_api import journal_sources
        profile = {"id": 55, "aptem_id": 42, "name": "Learner", "programme": "Marketing"}
        payload = {"learner": {"name": "Learner"}, "months": [{"month": "2026-09"}]}

        def summary(record, **kwargs):
            self.assertTrue(journal_sources.enabled())
            self.assertTrue(record["_view_as"])
            self.assertEqual(record["id"], 101)
            self.assertEqual(record["_canonical_profile"], profile)
            self.assertEqual(kwargs, {"include_open": True})
            return payload

        self.account = SimpleNamespace(role="staff", subject_id=None)
        with mock.patch("learner_api.canonical_learning.require_profile", return_value=profile), \
                mock.patch("learner_api.monthly_logs.summary_data", side_effect=summary):
            response = self.logs()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {**payload, "read_only": True, "csrf_token": ""})
        self.assertFalse(journal_sources.enabled())
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_monthly_log_detail_keeps_hours_and_rewrites_evidence_links(self):
        payload = {"month": "2026-09", "actual_hours": 7.5, "training_plan_target": 10,
                   "rows": [{"documents": [{"url": "/learner_api/monthly-logs/101/canonical-documents/5/"}]}]}
        with mock.patch("learner_api.canonical_learning.require_profile", return_value={}), \
                mock.patch("learner_api.monthly_logs.detail_data", return_value=payload) as read:
            response = self.logs(month="2026-09")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(read.call_args.kwargs, {"include_open": True})
        self.assertEqual(read.call_args.args[1], "2026-09")
        body = json.loads(response.content)
        self.assertEqual(body["actual_hours"], 7.5)
        self.assertEqual(body["training_plan_target"], 10)
        self.assertEqual(body["rows"][0]["documents"][0]["url"],
                         "/learner_api/employer-portal/9/learner/commercial/101/monthly-logs/canonical-documents/5/")

    def test_monthly_log_content_uses_the_shared_activity_reader(self):
        from django.http import JsonResponse
        payload = {"id": 4, "parts": [{"id": 6, "url": "/learner_api/monthly-logs/101/2026-09/activities/4/materials/6/"}]}
        with mock.patch("learner_api.canonical_learning.require_profile", return_value={}), \
                mock.patch("learner_api.monthly_logs.content_response", return_value=JsonResponse(payload)) as read:
            response = self.logs(month="2026-09", row_id=4)
        self.assertEqual(read.call_args.args[1:], ("2026-09", 4))
        self.assertEqual(json.loads(response.content)["parts"][0]["url"],
                         "/learner_api/employer-portal/9/learner/commercial/101/monthly-logs/2026-09/activities/4/materials/6/")

    def test_monthly_log_materials_and_documents_use_owned_readers(self):
        from django.http import HttpResponse
        for parts, helper, args in [
            ({"month": "2026-09", "row_id": 4, "material_id": 6}, "material_response", ("2026-09", 4, 6)),
            ({"file_id": 5, "document_source": "canonical"}, "canonical_document_response", (101, 5)),
            ({"file_id": "file-id"}, "document_response", (101, "file-id")),
        ]:
            with self.subTest(helper=helper), \
                    mock.patch("learner_api.canonical_learning.require_profile", return_value={}), \
                    mock.patch(f"learner_api.monthly_logs.{helper}", return_value=HttpResponse(b"file")) as read:
                self.assertEqual(self.logs(**parts).content, b"file")
                self.assertEqual(read.call_args.args[-len(args):], args)

    def test_monthly_log_reads_and_files_refuse_unowned_learners_and_writes(self):
        with mock.patch("learner_api.canonical_learning.require_profile") as profile:
            for parts in ({}, {"month": "2026-09"}, {"month": "2026-09", "row_id": 4}, {"file_id": 5}):
                self.learner.employer_id = 10
                self.assertEqual(self.logs(**parts).status_code, 403)
                self.learner.employer_id = 9
                self.assertEqual(self.logs(employer_id=8, **parts).status_code, 404)
                self.assertEqual(self.logs(method="post", **parts).status_code, 405)
            self.assertEqual(self.logs(learner_id=999).status_code, 404)
            profile.assert_not_called()

    def test_monthly_logs_preserve_missing_identity_and_activity_errors(self):
        from old_otjh.service import ServiceError
        with mock.patch("learner_api.canonical_learning.require_profile", side_effect=ServiceError("Identity needs review", "identity", 409)):
            self.assertEqual(self.logs().status_code, 409)
        with mock.patch("learner_api.canonical_learning.require_profile", return_value={}), \
                mock.patch("learner_api.monthly_logs.content_response", side_effect=ServiceError("Activity not found", "not_found", 404)):
            self.assertEqual(self.logs(month="2026-09", row_id=4).status_code, 404)


class EmployerPortalLearnerDetailTests(SimpleTestCase):
    def detail(self, **fields):
        columns = dict(
            pk=101, employer_id=9, username="Lee Learner", email="", phone_number="",
            programme="Programme", cohort="Cohort", employer="Test Employer",
            organization="Test Organization", programme_status="Active", onboarding_status="",
            start_date="2026-08-03", end_date="2027-08-02",
            learner_start_date="2026-10-01", learner_end_date="2027-10-25",
        )
        columns.update(fields)
        learner = SimpleNamespace(**columns)
        employer = SimpleNamespace(pk=9, full_name="Employer User")
        request = RequestFactory().get("/learner/")
        account = SimpleNamespace(role="employer", subject_id=9)
        with mock.patch("login.permissions.authenticate_request", return_value=account),                 mock.patch.object(employer_portal, "_employer_or_404", return_value=(employer, None)),                 mock.patch.object(employer_portal, "SOURCE_MODELS", {"commercial": _model(learner)}),                 mock.patch.object(employer_portal, "_review_signing_rows", return_value=[]),                 mock.patch.object(employer_portal, "_document_signing_rows", return_value=[]),                 mock.patch.object(employer_portal, "_performance", return_value={}),                 mock.patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "1"}):
            return employer_portal.employer_portal_learner(
                request, employer_id=9, kind="commercial", learner_id=101,
            )

    def test_returns_the_learners_organization_for_the_dashboard_header(self):
        response = self.detail()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["learner"]["organization"], "Test Organization")

    def test_returns_the_recorded_learner_dates_the_learners_own_header_shows(self):
        """Learner_start_date / Learner_end_date, beside the enrolment columns.

        The learner's own dashboard header (dashboard_header.header_identity)
        reads these two columns, so the employer's copy of that header has to
        receive them. Start_date / End_date are a different pair of columns and
        are empty for most learners.
        """
        learner = json.loads(self.detail().content)["learner"]

        self.assertEqual(learner["learnerStartDate"], "2026-10-01")
        self.assertEqual(learner["learnerEndDate"], "2027-10-25")
        self.assertEqual(learner["startDate"], "2026-08-03")
        self.assertEqual(learner["endDate"], "2027-08-02")

    def test_unrecorded_learner_dates_come_back_empty(self):
        learner = json.loads(
            self.detail(learner_start_date=None, learner_end_date=None).content)["learner"]

        self.assertEqual(learner["learnerStartDate"], "")
        self.assertEqual(learner["learnerEndDate"], "")


class EmployerReviewDocumentLabelsTests(SimpleTestCase):
    def test_signing_rows_use_the_public_review_type_for_both_sources(self):
        signatures = {"employer": {"required": True, "signed": False}}
        native = {
            "native-pr": ("progress_review", "Phase B.5 validation PR"),
            "native-mcm": ("mcm", "Global MCM"),
            "native-custom": ("gateway", "Gateway readiness"),
        }
        definitions = {key: {
            "template": {"reviewTypeCode": code, "name": name, "visibleTo": {"employer": True}},
            "signatures": signatures,
        } for key, (code, name) in native.items()}
        instances = [{"id": key, "status": "awaiting-signature"} for key in native]

        # The saved family wins. Older snapshots without it use the linked template.
        overlays = []
        for pk, (saved_family, template_family, name) in enumerate([
            ("PR", "MCM", "Phase B.5 validation PR"),
            (None, "MCM", "Phase B.5 validation MCM"),
            ("PR_SKILLS_RADAR", "PR", "Phase B.5 validation PR"),
            ("PSP", "PSP", "Workplace support plan"),
        ], start=1):
            snapshot = {"name": name}
            if saved_family:
                snapshot["templateSource"] = {"family": saved_family}
            overlays.append(SimpleNamespace(
                event_key=f"imported-review:{pk}", learner_id=102, source_review_id=pk,
                status="awaiting-signature", migrated_template_id=pk, template_snapshot=snapshot,
                migrated_template=SimpleNamespace(review_family=template_family),
                migrated_signatures=SimpleNamespace(all=lambda: []), signature_requirements={"employer": True},
            ))

        with (
            mock.patch.object(employer_portal.EnrolmentReview.objects, "filter") as enrolment,
            mock.patch.object(employer_portal.review_infrastructure_instance_rows, "list_review_instances_for_learners", return_value={"101": instances}),
            mock.patch.object(employer_portal.review_application_instance_definitions, "review_instance_signing_definitions", return_value=definitions),
            mock.patch.object(employer_portal.ImportedReviewInstance.objects, "select_related") as imported,
            mock.patch.object(employer_portal, "imported_document_dates", return_value={}),
        ):
            enrolment.return_value.exclude.return_value.order_by.return_value = []
            imported.return_value.prefetch_related.return_value.filter.return_value = overlays
            rows = employer_portal._review_signing_rows_for([("apprenticeship", 101, None), ("commercial", 102, None)])

        self.assertEqual({row["eventKey"]: row["label"] for row in rows["apprenticeship", 101]}, {
            "native-pr": "Progress Review", "native-mcm": "Monthly Coaching Meeting", "native-custom": "Gateway readiness",
        })
        self.assertEqual({row["eventKey"]: row["label"] for row in rows["commercial", 102]}, {
            "imported-review:1": "Progress Review", "imported-review:2": "Monthly Coaching Meeting",
            "imported-review:3": "Progress Review + Skills Radar", "imported-review:4": "Workplace support plan",
        })
        self.assertEqual(overlays[0].template_snapshot["name"], "Phase B.5 validation PR")


class EmployerPortalDocumentsTests(SimpleTestCase):
    """GET /learner_api/employer-portal/<employer_id>/documents/"""

    def setUp(self):
        self.factory = RequestFactory()
        self.account = SimpleNamespace(role="employer", subject_id=9)
        self.queried = []
        learners = [
            SimpleNamespace(pk=101, username="Aya Test", programme="Final Test", learner_type="commercial"),
            SimpleNamespace(pk=102, username="Ben Test", programme="Data L4", learner_type="apprenticeship"),
        ]

        def filter_learners(**kwargs):
            self.queried.append(kwargs)
            queryset = SimpleNamespace(order_by=lambda *fields: learners)
            # The list skips the legacy plan blobs; deferring keeps the same rows.
            queryset.defer = lambda *fields: queryset
            return queryset

        model = SimpleNamespace(all_learners=SimpleNamespace(filter=filter_learners))
        reviews = {101: [{"kind": "review", "eventKey": "e1", "label": "Progress Review", "signable": True, "signed": False}]}
        documents = {102: [{"kind": "document", "id": "d1", "label": "ILR", "signable": True, "signed": True}]}
        patches = [
            mock.patch("login.permissions.authenticate_request", side_effect=lambda request: self.account),
            mock.patch.object(employer_portal, "_employer_or_404",
                              return_value=(SimpleNamespace(pk=9, full_name="Test Employer"), None)),
            mock.patch.object(employer_portal, "SOURCE_MODELS", {"apprenticeship": model}),
            # Every learner's rows are read in one batched call, not one per learner.
            mock.patch.object(employer_portal, "_review_signing_rows_for", side_effect=lambda entries: {
                (kind, pk): reviews.get(pk, []) for kind, pk, _learner in entries}),
            mock.patch.object(employer_portal, "_document_signing_rows_for", side_effect=lambda keys: {
                (kind, pk): documents.get(pk, []) for kind, pk in keys}),
            mock.patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "1"}),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def get(self, employer_id=9, method="get"):
        request = getattr(self.factory, method)("/documents/")
        return employer_portal.employer_portal_documents(request, employer_id=employer_id)

    def test_lists_every_learners_items_with_their_owner(self):
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.queried, [{"employer_id": 9}])
        body = json.loads(response.content)
        self.assertEqual(body["employer"], {"id": "9", "name": "Test Employer"})
        self.assertEqual(body["outstandingTotal"], 1)
        self.assertEqual(body["items"], [
            {"kind": "review", "eventKey": "e1", "label": "Progress Review", "signable": True, "signed": False,
             "learner": {"id": "101", "kind": "commercial", "name": "Aya Test", "programme": "Final Test"}},
            {"kind": "document", "id": "d1", "label": "ILR", "signable": True, "signed": True,
             "learner": {"id": "102", "kind": "apprenticeship", "name": "Ben Test", "programme": "Data L4"}},
        ])

    def test_an_employer_cannot_list_another_employers_documents(self):
        self.assertEqual(self.get(employer_id=8).status_code, 404)
        self.assertEqual(self.queried, [])

    def test_learners_are_refused_and_writes_rejected(self):
        self.assertEqual(self.get(method="post").status_code, 405)
        self.account = SimpleNamespace(role="learner", subject_id=101)
        self.assertEqual(self.get().status_code, 403)


class _Cursor:
    """Answers each execute() with the next canned result set, recording the calls."""

    def __init__(self, results, calls):
        self.results, self.calls = list(results), calls
        self.db = SimpleNamespace(vendor='sqlite')

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        self.current = self.results.pop(0) if self.results else []

    def fetchall(self):
        return self.current

    def fetchone(self):
        return self.current[0] if self.current else None


class EmployerPortalAssignmentsTests(SimpleTestCase):
    """The employer's Assignments tab and its file links."""

    def setUp(self):
        self.factory = RequestFactory()
        self.account = SimpleNamespace(role="employer", subject_id=9)
        self.learner = SimpleNamespace(pk=101, employer_id=9)
        self.calls = []
        self.results = []
        connection = SimpleNamespace(cursor=lambda: _Cursor(self.results, self.calls))
        patches = [
            mock.patch("login.permissions.authenticate_request", side_effect=lambda request: self.account),
            mock.patch.object(employer_portal, "_employer_or_404", return_value=(SimpleNamespace(pk=9), None)),
            mock.patch.object(employer_portal, "SOURCE_MODELS", {"commercial": _model(self.learner)}),
            mock.patch("learner_api.identity.learner_profile_for_source", return_value=SimpleNamespace(pk=407)),
            mock.patch("django.db.connections", {"enrolment": connection}),
            mock.patch("learner_api.evidence_storage.azure_configured", return_value=True),
            mock.patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "1"}),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def request(self, path="/", **query):
        return self.factory.get(path, query)

    def test_lists_lms_and_legacy_assignments_without_marks_or_reports(self):
        from datetime import datetime, timezone as tz
        self.results.extend([
            [("comp-1", "Marketing plan", "Aya Modual", "Week 3", "accepted", datetime(2026, 9, 1, tzinfo=tz.utc), None)],
            [("f0000000-0000-0000-0000-000000000001", "plan.docx", "comp-1", None)],
        ])
        legacy_row = {"evidence_id": 77, "aptem_id": 5, "component_id": 1, "evidence_name": "Old essay.pdf",
                      "component_name": "Legacy module", "evidence_status": "Referred", "file_blob": "b/essay.pdf",
                      "report_blob": "b/report.pdf", "feedbacks": "[]", "submission_date": None, "activity_date": None,
                      "learner_name": "Aya", "programme_name": "Final Test", "run_id": 1}
        with mock.patch("learner_api.legacy_assignments.classified_rows", return_value=[legacy_row]):
            response = employer_portal.employer_portal_learner_assignments(
                self.request(), employer_id=9, kind="commercial", learner_id=101)
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)["assignments"]
        self.assertEqual(body[0], {
            "id": "lms:comp-1", "source": "lms", "title": "Marketing plan", "moduleTitle": "Aya Modual",
            "weekTitle": "Week 3", "status": "accepted", "submittedAt": "2026-09-01T00:00:00+00:00",
            "files": [{"source": "lms", "id": "f0000000-0000-0000-0000-000000000001", "name": "plan.docx"}],
        })
        self.assertEqual(body[1]["source"], "aptem")
        self.assertEqual(body[1]["status"], "referred")
        # The learner's upload only: the assessor's report is not offered.
        self.assertEqual(body[1]["files"], [{"source": "aptem", "id": "77", "activityId": "aptem:5:evidence:77", "name": "Old essay.pdf"}])
        # Drafts are excluded and the learner is the one in the URL, checked above.
        submissions_sql, params = self.calls[0]
        self.assertIn("status <> 'draft'", submissions_sql)
        self.assertEqual(params, ["commercial", 407])
        self.assertNotIn("coach_feedback", submissions_sql)
        self.assertNotIn("quality_score", submissions_sql)

    def test_file_link_requires_an_approved_file_on_a_submitted_assignment(self):
        self.results.append([("commercial/101/comp-1/f.docx", "plan.docx")])
        with mock.patch("learner_api.evidence_storage.get_download_sas", return_value="https://sas.example/f") as sas:
            response = employer_portal.employer_portal_assignment_file(
                self.request(), employer_id=9, kind="commercial", learner_id=101,
                file_id="f0000000-0000-0000-0000-000000000001")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {"url": "https://sas.example/f"})
        sql, params = self.calls[0]
        self.assertIn("f.status = 'approved'", sql)
        self.assertIn("s.status <> 'draft'", sql)
        self.assertEqual(params, [
            "f0000000-0000-0000-0000-000000000001", "commercial", 407, 407,
        ])
        sas.assert_called_once()

    def test_unknown_file_is_not_found(self):
        self.results.append([])
        response = employer_portal.employer_portal_assignment_file(
            self.request(), employer_id=9, kind="commercial", learner_id=101,
            file_id="f0000000-0000-0000-0000-000000000009")
        self.assertEqual(response.status_code, 404)

    def test_legacy_link_opens_the_learner_file_and_checks_the_evidence(self):
        row = {"evidence_id": 77, "evidence_name": "Old essay.pdf", "file_blob": "b/essay.pdf"}
        with mock.patch("learner_api.legacy_assignments.classified_rows", return_value=[row]) as rows, \
                mock.patch("learner_api.evidence_storage.get_download_sas", return_value="https://sas.example/e") as sas:
            ok = employer_portal.employer_portal_legacy_assignment_file(
                self.request(activityId="aptem:5:evidence:77"), employer_id=9, kind="commercial", learner_id=101, evidence_id="77")
            wrong = employer_portal.employer_portal_legacy_assignment_file(
                self.request(activityId="aptem:5:evidence:77"), employer_id=9, kind="commercial", learner_id=101, evidence_id="78")
        self.assertEqual(ok.status_code, 200)
        rows.assert_called_with("commercial", 101, "aptem:5:evidence:77")
        sas.assert_called_once_with("fetch-aptem-evidences", "b/essay.pdf", filename="Old essay.pdf")
        self.assertEqual(wrong.status_code, 404)

    def test_another_employers_learner_and_learner_accounts_are_refused(self):
        self.learner.employer_id = 10
        self.assertEqual(employer_portal.employer_portal_learner_assignments(
            self.request(), employer_id=9, kind="commercial", learner_id=101).status_code, 403)
        self.assertEqual(employer_portal.employer_portal_assignment_file(
            self.request(), employer_id=9, kind="commercial", learner_id=101,
            file_id="f0000000-0000-0000-0000-000000000001").status_code, 403)
        self.assertEqual(self.calls, [])
        self.learner.employer_id = 9
        self.account = SimpleNamespace(role="learner", subject_id=101)
        self.assertEqual(employer_portal.employer_portal_learner_assignments(
            self.request(), employer_id=9, kind="commercial", learner_id=101).status_code, 403)
