"""Pure/fully mocked tests: never create a test database or change stored data."""
import io
import json
from datetime import date
from copy import deepcopy
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from django.core import signing
from django.test import RequestFactory, SimpleTestCase, override_settings
from pptx import Presentation

from .monthly_assignment import assignment_checks, coaching_booking_bounds, booked_coaching, export_presentation, month_bounds, presentation_fingerprint, valid_answer_file, valid_presentation


@override_settings(SECRET_KEY="monthly-assignment-test-key")
class MonthlyAssignmentTests(SimpleTestCase):
    def payload(self):
        sentence = " ".join(["learning"] * 25)
        monthly = {
            "version": 2, "month": "2026-09", "understood": sentence, "gainedSkills": sentence,
            "evidence": [{"id": "file-1", "name": "report.pdf", "points": "1"}],
            "claims": [{"code": "K1", "explanation": sentence, "evidenceIds": ["file-1"]}],
            "plannedReviewed": True, "newKnowledge": True, "newSkills": True, "sharingConsent": True,
            "lmsReflection": sentence, "integratedReflection": sentence, "careerImpact": sentence,
            "jobImpact": sentence, "employerImpact": sentence, "employerBenefit": True,
            "actionPlan": sentence, "epaPreparedness": sentence, "meetingKey": "meeting-1",
            "slides": [{"title": "My work", "body": sentence}], "presentationReviewed": True,
        }
        payload = {"learnerKind": "commercial", "learnerId": "1", "activityId": "COMP-1", "activityType": "assignment",
                   "assignmentAnswer": " ".join(["work"] * 120), "whatYouLearned": sentence,
                   "businessImpact": sentence, "actualTimeHours": "8", "monthlyAssignment": monthly}
        monthly["presentationToken"] = signing.dumps(presentation_fingerprint(payload), salt="monthly-assignment-pptx")
        return payload

    def checks(self, payload, **kwargs):
        return {c["key"]: c["passed"] for c in assignment_checks(payload, evidence_ids=kwargs.get("evidence_ids", {"file-1"}), meeting_booked=kwargs.get("meeting_booked", True), allowed_ksbs={"K1"}, claimed_hours=kwargs.get("claimed_hours", {}), today=kwargs.get("today"), answer_file_valid=kwargs.get("answer_file_valid"))}

    def test_complete_submission_has_thirteen_passing_checks_and_no_six_hour_cap(self):
        checks = self.checks(self.payload())
        self.assertEqual(len(checks), 13)
        self.assertTrue(all(checks.values()))

    def test_empty_draft_is_safe_to_check_but_not_ready(self):
        checks = self.checks({}, meeting_booked=False)
        self.assertTrue(checks.pop("evidence"))
        self.assertFalse(any(checks.values()))

    def test_scanned_answer_file_replaces_text_but_not_learning_statements(self):
        payload = self.payload()
        payload['assignmentAnswer'] = ''
        payload['monthlyAssignment']['answerFile'] = {'id': 'answer-1', 'name': 'Work.docx'}
        self.assertTrue(self.checks(payload, answer_file_valid=True)['answer'])
        payload['whatYouLearned'] = ''
        checks = self.checks(payload, answer_file_valid=True)
        self.assertTrue(checks['answer'])
        self.assertFalse(checks['learning'])
        self.assertFalse(self.checks(payload, answer_file_valid=False)['answer'])

    def test_selected_answer_file_must_belong_to_this_assignment_and_be_a_document(self):
        from unittest.mock import MagicMock, patch
        payload = self.payload()
        payload['monthlyAssignment']['answerFile'] = {'id': 'answer-1', 'name': 'actual.docx'}
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [(101,)]
        cursor.fetchone.return_value = ('actual.docx',)
        with patch('learner_api.monthly_assignment.connections', {'enrolment': connection}):
            self.assertTrue(valid_answer_file(payload))
            identity_sql, identity_params = cursor.execute.call_args_list[0].args
            self.assertIn('from "Learner".learners', identity_sql)
            self.assertEqual(identity_params, [1, 'commercial'])
            sql, params = cursor.execute.call_args.args
            self.assertIn("status = 'approved'", sql)
            self.assertIn('section_ref = %s', sql)
            self.assertEqual(params[:4], ['answer-1', 'commercial', 101, 'COMP-1'])
            payload['monthlyAssignment']['answerFile']['name'] = 'Forged.pdf'
            self.assertFalse(valid_answer_file(payload))
            payload['monthlyAssignment']['answerFile']['name'] = 'actual.docx'
            cursor.fetchone.return_value = ('video.mp4',)
            self.assertFalse(valid_answer_file(payload))
            cursor.fetchone.return_value = None
            self.assertFalse(valid_answer_file(payload))

    def test_topic_time_must_match_total_and_stay_on_or_before_today(self):
        payload = self.payload()
        payload['actualTimeHours'] = '3.75'
        rows = [dict(topic='Research', hours='1.5', date='2026-09-01'),
                dict(topic='Writing', hours='2.25', date='2026-10-01')]
        payload['monthlyAssignment']['timeEntries'] = rows
        self.assertTrue(self.checks(payload, today=date(2026, 11, 23))['hours'])
        for invalid in [dict(date='2026-12-01'), dict(date='2026-09-31'), dict(date='2026-09-05'), dict(date='2026-09-06'),
                        dict(topic=' '), dict(hours='-1'), dict(hours='NaN')]:
            with self.subTest(invalid=invalid):
                changed = deepcopy(payload)
                changed['monthlyAssignment']['timeEntries'][0].update(invalid)
                self.assertFalse(self.checks(changed, today=date(2026, 11, 23))['hours'])
        payload['actualTimeHours'] = '4'
        self.assertFalse(self.checks(payload, today=date(2026, 11, 23))['hours'])
        payload['monthlyAssignment']['timeEntries'] = []
        self.assertFalse(self.checks(payload)['hours'])

    def test_topic_time_rejects_bank_holidays_but_allows_past_working_days(self):
        payload = self.payload()
        payload['monthlyAssignment']['month'] = '2026-12'
        payload['monthlyAssignment']['timeEntries'] = [dict(topic='Research', hours='8', date='2026-12-25')]
        self.assertFalse(self.checks(payload, today=date(2026, 12, 31))['hours'])
        payload['monthlyAssignment']['timeEntries'][0]['date'] = '2026-12-28'
        self.assertFalse(self.checks(payload, today=date(2026, 12, 31))['hours'])
        payload['monthlyAssignment']['month'] = '2025-12'
        payload['monthlyAssignment']['timeEntries'][0]['date'] = '2025-12-24'
        self.assertTrue(self.checks(payload, today=date(2026, 12, 31))['hours'])

    def test_eight_hour_limit_is_per_working_day_not_per_assignment(self):
        payload = self.payload()
        payload['monthlyAssignment']['timeEntries'] = [dict(topic='Research', hours='8', date='2026-09-01'), dict(topic='Writing', hours='8', date='2026-09-02')]
        payload['actualTimeHours'] = '16'
        self.assertTrue(self.checks(payload)['hours'])
        payload['monthlyAssignment']['timeEntries'][0]['hours'] = '8.01'
        payload['actualTimeHours'] = '16.01'
        self.assertFalse(self.checks(payload)['hours'])

    def test_submission_without_evidence_passes_all_checks(self):
        payload = self.payload()
        monthly = payload['monthlyAssignment']
        monthly['evidence'] = []
        monthly['claims'][0]['evidenceIds'] = []
        monthly['presentationToken'] = signing.dumps(presentation_fingerprint(payload), salt='monthly-assignment-pptx')
        self.assertTrue(all(self.checks(payload).values()))

    def test_ksb_evidence_selection_is_optional_even_with_attachments(self):
        payload = self.payload()
        payload['monthlyAssignment']['claims'][0]['evidenceIds'] = []
        self.assertTrue(self.checks(payload)['ksbs'])

    def test_optional_evidence_does_not_accept_invalid_items_or_dangling_references(self):
        payload = self.payload()
        payload['monthlyAssignment']['evidence'].append({'id': 'link:bad', 'url': 'javascript:alert(1)'})
        self.assertFalse(self.checks(payload)['evidence'])
        payload = self.payload()
        payload['monthlyAssignment']['claims'][0]['evidenceIds'].append('missing-file')
        self.assertFalse(self.checks(payload)['ksbs'])

    def test_import_flag_from_a_client_does_not_bypass_checks(self):
        for payload in [{"submissionOrigin": "imported_legacy"}, {"monthlyAssignment": {"version": 1, "imported": True}}]:
            self.assertFalse(self.checks(payload)["answer"])
            self.assertFalse(self.checks(payload)["presentation"])

    def test_evidence_must_belong_to_learner_and_be_approved(self):
        checks = self.checks(self.payload(), evidence_ids=set())
        self.assertFalse(checks["evidence"])
        self.assertFalse(checks["ksbs"])

    def test_evidence_must_reference_existing_answer_points(self):
        for points in ["0", "2", "1,abc", ","]:
            payload = self.payload()
            payload["monthlyAssignment"]["evidence"][0]["points"] = points
            self.assertFalse(self.checks(payload)["evidence"], points)

    def test_answer_point_numbers_are_optional_without_bypassing_evidence_ownership(self):
        for points in ["", "   ", None]:
            payload = self.payload()
            payload["monthlyAssignment"]["evidence"][0]["points"] = points
            checks = self.checks(payload)
            self.assertTrue(checks["evidence"])
            self.assertTrue(checks["ksbs"])
            self.assertFalse(self.checks(payload, evidence_ids=set())["evidence"])

    def test_http_links_can_be_used_but_javascript_cannot(self):
        payload = self.payload()
        entry = payload["monthlyAssignment"]["evidence"][0]
        entry.update(id="link:1", url="https://example.com/report")
        self.assertTrue(self.checks(payload)["evidence"])
        entry["url"] = "javascript:alert(1)"
        self.assertFalse(self.checks(payload)["evidence"])

    def test_unknown_and_duplicate_ksbs_are_rejected(self):
        payload = self.payload()
        payload["monthlyAssignment"]["claims"][0]["code"] = "UNKNOWN"
        self.assertFalse(self.checks(payload)["ksbs"])
        payload = self.payload()
        payload["monthlyAssignment"]["claims"] *= 2
        self.assertFalse(self.checks(payload)["ksbs"])

    def test_hours_no_longer_depend_on_a_working_hours_confirmation(self):
        """The confirmation checkbox is gone; the Finish gate replaced it.

        Working-hours validation now happens once, at Finish/Submit, against
        the real click (see learner_api.working_rules). The quality check is
        back to judging the time entries themselves, so an out-of-hours flag on
        the payload -- and the legacy confirmation keys, which keep their old
        meaning on historical records -- no longer decide it either way.
        """
        payload = self.payload()
        payload["outsideWorkingHours"] = True
        self.assertTrue(self.checks(payload)["hours"])

        for key in ("outsideWorkingHoursConfirmed", "insideWorkingHoursConfirmed"):
            denied = {**payload, key: False}
            self.assertTrue(self.checks(denied)["hours"], key)

    def test_hours_still_reject_a_non_working_date(self):
        # The entry-level rule the check has always owned is untouched.
        payload = self.payload()
        payload["monthlyAssignment"]["timeEntries"] = [
            {"topic": "Research", "hours": 8, "date": "2026-09-25"},   # a Friday
        ]
        self.assertTrue(self.checks(payload)["hours"])

        payload["monthlyAssignment"]["timeEntries"] = [
            {"topic": "Research", "hours": 8, "date": "2026-09-27"},   # a Sunday
        ]
        self.assertFalse(self.checks(payload)["hours"])

    def test_hours_reject_zero_negative_nonfinite_or_invalid(self):
        for value in ["0", "-1", "NaN", "Infinity", "bad"]:
            payload = self.payload()
            payload["actualTimeHours"] = value
            self.assertFalse(self.checks(payload)["hours"], value)

    def test_declared_booking_is_not_enough(self):
        self.assertFalse(self.checks(self.payload(), meeting_booked=False)["meeting"])

    def test_presentation_edit_or_identity_change_invalidates_export(self):
        payload = self.payload()
        self.assertTrue(valid_presentation(payload))
        for field, value in [("learnerId", "2"), ("activityId", "OTHER")]:
            modified = {**payload, field: value}
            self.assertFalse(valid_presentation(modified))
        payload["monthlyAssignment"]["slides"][0]["body"] += " edit"
        self.assertFalse(valid_presentation(payload))

    def test_review_checkbox_without_export_is_not_enough(self):
        payload = self.payload()
        payload["monthlyAssignment"]["presentationToken"] = "forged"
        self.assertFalse(valid_presentation(payload))

    def test_answer_edits_invalidate_presentation_but_timer_and_booking_do_not(self):
        payload = self.payload()
        payload["actualTimeHours"] = "9"
        payload["monthlyAssignment"]["step"] = 7
        payload["monthlyAssignment"]["meetingKey"] = "another-booking"
        self.assertTrue(valid_presentation(payload))
        payload["assignmentAnswer"] += " New workplace outcome."
        self.assertFalse(valid_presentation(payload))

    def test_month_boundaries_include_leap_year(self):
        self.assertEqual(month_bounds("2028-02")[1].day, 29)
        self.assertEqual(month_bounds("2026-09")[1].day, 30)
        self.assertEqual(month_bounds("2026-99"), (None, None))

    @patch("learner_api.monthly_assignment.resubmission_booking_satisfied", return_value=False)
    @patch("learner_api.calendar._learner_calendar_record")
    def test_coaching_uses_real_owned_meeting_on_any_date(self, get_record, _resubmission):
        from datetime import date
        record = SimpleNamespace(event_type="mcr", scheduled_date=date(2026, 9, 21), status="scheduled")
        get_record.return_value = record
        self.assertTrue(booked_coaching(self.payload()))
        get_record.assert_called_with("commercial", 1, "meeting-1")
        # The old monthly windows no longer limit which booked MCM counts.
        for day in (date(2026, 9, 20), date(2026, 10, 5), date(2026, 10, 6)):
            record.scheduled_date = day
            self.assertTrue(booked_coaching(self.payload()))
        record.scheduled_date = None
        self.assertFalse(booked_coaching(self.payload()))
        record.scheduled_date = date(2026, 10, 6)
        self.assertEqual(coaching_booking_bounds("2026-12"), (date(2026, 12, 20), date(2027, 1, 5)))
        record.scheduled_date = date(2026, 9, 30)
        record.status = "cancelled"
        self.assertFalse(booked_coaching(self.payload()))

    def test_export_is_a_real_powerpoint_and_signs_its_contents(self):
        payload = self.payload()
        request = RequestFactory().post("/", data=json.dumps(payload), content_type="application/json")
        response = unwrap(export_presentation)(request)
        self.assertEqual(response.status_code, 200)
        deck = Presentation(io.BytesIO(response.content))
        self.assertEqual(deck.slides[0].shapes.title.text, "MCM Meeting")
        payload["monthlyAssignment"]["presentationToken"] = response["X-Presentation-Token"]
        self.assertTrue(valid_presentation(payload))

    def test_export_rejects_empty_or_malformed_slides(self):
        for slides in [[], [None], [{"title": "Title", "body": ""}]]:
            payload = deepcopy(self.payload())
            payload["monthlyAssignment"]["slides"] = slides
            response = unwrap(export_presentation)(RequestFactory().post("/", data=json.dumps(payload), content_type="application/json"))
            self.assertEqual(response.status_code, 400)


class ImportedCoachingBookingTests(SimpleTestCase):
    """Imported appointments count without manufacturing an LMS/Teams booking."""

    def setUp(self):
        self.payload = {
            "learnerKind": "commercial", "learnerId": "101", "activityId": "COMP-1",
            "activityType": "assignment", "assignmentTopicId": "2",
            "monthlyAssignment": {"month": "2026-10", "meetingKey": "imported-review:synthetic-mcm"},
        }
        self.source = SimpleNamespace(pk=101, aptem_id="500")
        self.profile = SimpleNamespace(id=202, aptem_id=500)
        self.event = {
            "eventKey": "imported-review:synthetic-mcm", "learnerId": "202",
            "source": "mcr", "reviewSource": "aptem", "sourceStatus": "scheduled",
            "status": "scheduled", "scheduledDate": "2026-10-28", "scheduledTime": "09:30",
            "calendarEventKey": None,
        }
        self.models = {kind: MagicMock() for kind in ("commercial", "apprenticeship")}
        for model in self.models.values():
            model.all_learners.filter.return_value.first.return_value = self.source
        self.patch("learner_api.calendar.SOURCE_MODELS", self.models)
        self.record = self.patch("learner_api.calendar._learner_calendar_record", return_value=None)
        self.events = self.patch("learner_api.calendar.coaching_events_for_learner", return_value=[self.event])
        self.profiles = self.patch("coach_api.review_sources.review_profile_for_source", return_value=self.profile)
        self.patch("learner_api.monthly_assignment.resubmission_booking_satisfied", return_value=False)

    def patch(self, target, *args, **kwargs):
        patcher = patch(target, *args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_owned_imported_appointments_count_for_both_learner_types(self):
        for kind in self.models:
            for status in ("scheduled", "in-progress", "completed", "awaiting-signature"):
                with self.subTest(kind=kind, status=status):
                    self.payload["learnerKind"] = kind
                    self.event.update(status=status, sourceStatus=status)
                    self.assertTrue(booked_coaching(self.payload))
                    self.models[kind].all_learners.filter.assert_called_with(pk=101)
                    self.events.assert_called_with(self.source, self.profile, only_sources={"mcr"}, dates_only=True)

    def test_quality_check_accepts_the_same_imported_booking_as_the_calendar(self):
        from .monthly_assignment import check_assignment
        response = unwrap(check_assignment)(RequestFactory().post(
            "/", data=json.dumps(self.payload), content_type="application/json"))
        self.assertEqual(response.status_code, 200)
        meeting = next(check for check in json.loads(response.content)["checks"] if check["key"] == "meeting")
        self.assertTrue(meeting["passed"])

    def test_imported_booking_is_shared_without_rewriting_the_original_topic(self):
        from .assignment_topics import inherit_coaching_booking
        rows = [("1", "submitted_for_tutor_review", deepcopy(self.payload))]
        original = deepcopy(rows)
        self.payload["monthlyAssignment"]["meetingKey"] = ""
        inherit_coaching_booking(self.payload, rows)
        self.assertEqual(self.payload["monthlyAssignment"]["meetingKey"], self.event["eventKey"])
        self.assertEqual(rows, original)

    def test_unbooked_cancelled_wrong_type_and_unowned_imports_do_not_count(self):
        for changes in (
            {"status": "not-scheduled"}, {"status": "cancelled"}, {"status": "pending"},
            {"sourceStatus": "not-scheduled", "status": "in-progress"},
            {"scheduledDate": None}, {"source": "progress-review"}, {"reviewSource": "curriculum"},
            {"learnerId": "999"}, {"eventKey": "imported-review:another-mcm"},
            {"calendarEventKey": "unresolved-local-booking"},
        ):
            with self.subTest(changes=changes):
                self.events.return_value = [{**self.event, **changes}]
                self.assertFalse(booked_coaching(self.payload))

    def test_missing_or_ambiguous_import_does_not_count(self):
        for events in ([], [self.event, self.event]):
            with self.subTest(count=len(events)):
                self.events.return_value = events
                self.assertFalse(booked_coaching(self.payload))

    def test_existing_invalid_local_booking_cannot_fall_back_to_imported_status(self):
        for changes in ({"status": "cancelled"}, {"scheduled_date": None}, {"event_type": "review"}):
            with self.subTest(changes=changes):
                self.record.return_value = SimpleNamespace(**{
                    "event_type": "mcr", "status": "scheduled", "scheduled_date": "2026-10-28", **changes})
                self.assertFalse(booked_coaching(self.payload))
        self.events.assert_not_called()

    def test_missing_or_conflicting_source_identity_cannot_use_imported_booking(self):
        for profile in (None, SimpleNamespace(id=202, aptem_id=999)):
            with self.subTest(profile=profile):
                self.profiles.return_value = profile
                self.assertFalse(booked_coaching(self.payload))
        self.models["commercial"].all_learners.filter.return_value.first.return_value = None
        self.assertFalse(booked_coaching(self.payload))
        self.events.assert_not_called()

    def test_missing_month_or_key_does_not_count(self):
        for changes in ({"month": "invalid"}, {"meetingKey": ""}, {"meetingKey": "missing-native-key"}):
            with self.subTest(changes=changes):
                payload = deepcopy(self.payload)
                payload["monthlyAssignment"].update(changes)
                self.assertFalse(booked_coaching(payload))
        self.events.assert_not_called()

    def test_source_failure_is_reported_instead_of_claiming_no_booking(self):
        from django.db import DatabaseError
        from .monthly_assignment import check_assignment
        self.events.side_effect = DatabaseError("Synthetic read failure")
        response = unwrap(check_assignment)(RequestFactory().post(
            "/", data=json.dumps(self.payload), content_type="application/json"))
        self.assertEqual(response.status_code, 503)


class MonthlyDraftPersistenceTests(SimpleTestCase):
    def post(self, payload, existing=None):
        from .reflection_submissions import _submit_reflection
        cursor = MagicMock()
        cursor.fetchall.return_value = [(301,)]  # Canonical owner of enrolment route 1.
        cursor.fetchone.side_effect = [existing, ("submission-1",)]
        with patch("learner_api.reflection_submissions.connections") as connections_mock, \
             patch("learner_api.reflection_submissions.transaction.atomic"), \
             patch("learner_api.reflection_submissions._reflection_lineage", return_value={}), \
             patch("learner_api.live_session_access.access_refusal", return_value=None):
            connections_mock.__getitem__.return_value.cursor.return_value.__enter__.return_value = cursor
            response = unwrap(_submit_reflection)(RequestFactory().post("/", data=json.dumps(payload), content_type="application/json"))
        return response, cursor

    def test_draft_without_booking_keeps_presentation_and_defers_booking_decision(self):
        monthly = {"version": 2, "month": "2026-09", "meetingKey": "", "timeEntries": [],
                   "uploadedPresentation": {"id": "slides-1", "name": "Report.pptx"}, "presentationReviewed": True}
        with patch("learner_api.monthly_assignment.assignment_checks") as checks:
            response, cursor = self.post({"learnerKind": "commercial", "learnerId": "1", "activityId": "C1",
                                          "activityType": "assignment", "submissionMode": "draft", "monthlyAssignment": monthly})
        self.assertEqual(response.status_code, 201)
        checks.assert_not_called()
        from .test_reflection_writers_no_db import insert_values
        _, values = insert_values(cursor)
        stored = json.loads(values["full_submission"])
        self.assertEqual(stored["monthlyAssignment"], monthly)
        self.assertNotIn("qualityChecks", stored)

    def test_partial_drafts_are_saved_without_new_submission_checks(self):
        payload = {"learnerKind": "commercial", "learnerId": "1", "activityId": "C1", "activityType": "assignment",
                   "submissionMode": "draft", "monthlyAssignment": {"version": 2, "actionPlan": "Unfinished"}}
        response, cursor = self.post(payload)
        self.assertEqual(response.status_code, 201)
        from .test_reflection_writers_no_db import insert_values
        _, values = insert_values(cursor)
        self.assertEqual(values["learner_id"], 301)
        self.assertEqual(values["legacy_enrolment_id"], "1")
        self.assertEqual(values["status"], "draft")
        stored = json.loads(values["full_submission"])
        self.assertEqual(stored["monthlyAssignment"]["actionPlan"], "Unfinished")
        self.assertEqual(stored["submissionOrigin"], "learner")

    def test_client_cannot_set_import_provenance_even_on_a_draft(self):
        response, cursor = self.post({"learnerKind": "commercial", "learnerId": "1", "activityId": "C1", "activityType": "assignment", "submissionMode": "draft", "submissionOrigin": "imported_legacy"})
        self.assertEqual(response.status_code, 201)
        from .test_reflection_writers_no_db import insert_values
        _, values = insert_values(cursor)
        self.assertEqual(json.loads(values["full_submission"])["submissionOrigin"], "learner")

    def test_late_draft_cannot_overwrite_a_submitted_assignment(self):
        response, cursor = self.post({"learnerKind": "commercial", "learnerId": "1", "activityId": "C1", "activityType": "assignment", "submissionMode": "draft"}, ("submitted_for_tutor_review", {}))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(cursor.execute.call_count, 3)
        self.assertFalse(any("insert into" in call.args[0].lower() for call in cursor.execute.call_args_list))

    def test_imported_history_is_not_overwritten_by_learner_form(self):
        response, cursor = self.post({"learnerKind": "commercial", "learnerId": "1", "activityId": "C1", "activityType": "assignment", "submissionMode": "draft"}, ("draft", {"submissionOrigin": "imported_legacy"}))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(cursor.execute.call_count, 3)
        self.assertFalse(any("insert into" in call.args[0].lower() for call in cursor.execute.call_args_list))

    @patch("learner_api.monthly_assignment.assignment_checks", return_value=[{"passed": True}])
    @patch("learner_api.reflection_submissions._reflection_lineage", return_value={
        "progress_entry_id": "progress-1", "component_ref": "C1", "module_ref": "M1",
        "week_ref": "W1", "programme_ref": "P1", "cohort_ref": "", "group_ref": "",
    })
    @patch("learner_api.monthly_assignment.transaction.atomic")
    @patch("learner_api.monthly_assignment.connections")
    def test_progress_and_final_submission_share_transaction(self, connection_mock, atomic, lineage, checks):
        from .monthly_assignment import complete_saved_assignment
        cursor = connection_mock.__getitem__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("submission-1", "draft", {"actualTimeHours": "1", "monthlyAssignment": {"claims": [{"code": "K1"}]}})
        save = MagicMock()
        record = {}
        complete_saved_assignment("commercial", "1", "C1", record, save)
        atomic.assert_called_once_with(using="enrolment")
        self.assertIn("pg_advisory_xact_lock", cursor.execute.call_args_list[0].args[0])
        self.assertIn("FOR UPDATE", cursor.execute.call_args_list[1].args[0])
        self.assertEqual(record["ksbs"], ["K1"])
        save.assert_called_once()
        self.assertIn("UPDATE", cursor.execute.call_args_list[-1].args[0])
        self.assertEqual(cursor.execute.call_args_list[-1].args[1][-8:],
                         ["progress-1", "C1", "P1", "", "", "M1", "W1", "submission-1"])

    @patch("learner_api.monthly_assignment.assignment_checks", return_value=[{"passed": True}])
    @patch("learner_api.monthly_assignment.transaction.atomic")
    @patch("learner_api.monthly_assignment.connections")
    def test_failed_progress_never_marks_assignment_submitted(self, connection_mock, atomic, checks):
        from .monthly_assignment import complete_saved_assignment
        cursor = connection_mock.__getitem__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("submission-1", "draft", {"actualTimeHours": "1", "monthlyAssignment": {"claims": []}})
        with self.assertRaisesRegex(ValueError, "Progress failed"):
            complete_saved_assignment("commercial", "1", "C1", {}, MagicMock(side_effect=ValueError("Progress failed")))
        self.assertEqual(cursor.execute.call_count, 2)


class ExtendedCoachingWindowTests(SimpleTestCase):
    def test_next_month_window_and_year_rollover(self):
        from datetime import date
        from .monthly_assignment import coaching_booking_windows
        self.assertEqual(coaching_booking_windows('2026-09'), [
            (date(2026, 9, 20), date(2026, 10, 5)),
            (date(2026, 10, 20), date(2026, 11, 5)),
        ])
        self.assertEqual(coaching_booking_windows('2026-12')[1],
                         (date(2027, 1, 20), date(2027, 2, 5)))
        self.assertEqual(coaching_booking_windows('invalid'), [])
