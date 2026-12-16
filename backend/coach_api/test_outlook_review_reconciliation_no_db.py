"""Safety decisions for Outlook reconciliation without database or live Graph I/O."""
import json
from datetime import date, datetime, time, timezone
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import outlook_review_reconciliation as reconciliation
from .models import CoachCalendarEvent, ImportedReviewInstance


class OutlookReviewReconciliationTests(SimpleTestCase):
    def booking(self, *, stable_id=""):
        return SimpleNamespace(
            pk=1, learner_id=7, event_key="imported-review:synthetic",
            event_type="progress-review", duration_minutes=60,
            owner_email="coach@example.test", graph_organizer_email="coach@example.test",
            graph_event_id="regular-id", graph_immutable_event_id=stable_id,
            scheduled_date=date(2027, 1, 15), scheduled_time=time(11),
            updated_at=datetime(2026, 12, 14, tzinfo=timezone.utc),
            status=CoachCalendarEvent.STATUS_SCHEDULED,
            sync_state=CoachCalendarEvent.SYNC_SYNCED,
        )

    def run_day(self, booking, responses, *, in_scope=True,
                translation=RuntimeError("Translation unavailable")):
        query = MagicMock()
        query.filter.return_value = query
        query.exclude.return_value.order_by.return_value.__getitem__.return_value = [booking]
        with patch.object(CoachCalendarEvent.objects, "filter", return_value=query), \
                patch.object(reconciliation, "_in_scope_review", return_value=in_scope), \
                patch.object(reconciliation, "_get_event", side_effect=responses) as get_event, \
                patch("coach_api.views.translate_outlook_event_id",
                      side_effect=translation if isinstance(translation, Exception) else None,
                      return_value=None if isinstance(translation, Exception) else translation), \
                patch.object(reconciliation, "_mark_conflict", return_value=True) as conflict, \
                patch.object(reconciliation, "_release_removed_review", return_value=True) as release, \
                patch.object(reconciliation, "_remember_immutable_id") as remember:
            result = reconciliation.reconcile_owner_day(
                "coach@example.test", date(2027, 1, 15), allowed_learner_ids={7},
            )
        return result, get_event, conflict, release, remember

    def test_missing_legacy_id_keeps_lms_reservation(self):
        result, get_event, conflict, release, _ = self.run_day(self.booking(), [None])
        self.assertEqual(result, {"released": 0, "releasedEventKeys": [], "needsReview": 1})
        self.assertEqual(get_event.call_count, 1)
        conflict.assert_called_once()
        release.assert_not_called()

    def test_unrelated_imported_review_is_outside_reconciliation(self):
        result, get_event, conflict, release, _ = self.run_day(
            self.booking(), [], in_scope=False,
        )
        self.assertEqual(result, {"released": 0, "releasedEventKeys": [], "needsReview": 0})
        get_event.assert_not_called()
        conflict.assert_not_called()
        release.assert_not_called()

    def test_imported_family_uses_aptem_type_instead_of_calendar_type(self):
        booking = self.booking()
        booking.review_instance_id = ""
        with patch.object(reconciliation, "connections") as databases:
            cursor = databases.__getitem__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchall.return_value = [("Personal Support Plan",)]
            self.assertTrue(reconciliation._in_scope_review(booking))
            cursor.fetchall.return_value = [("Progress Review",)]
            self.assertTrue(reconciliation._in_scope_review(booking))
            cursor.fetchall.return_value = [("Unrelated Review",)]
            self.assertFalse(reconciliation._in_scope_review(booking))

    def test_translated_legacy_id_and_immutable_404_release_booking(self):
        result, get_event, conflict, release, _ = self.run_day(
            self.booking(), [None, None], translation="stable-id")
        self.assertEqual(result["released"], 1)
        self.assertEqual(get_event.call_count, 2)
        conflict.assert_not_called()
        release.assert_called_once()

    def test_two_missing_ids_release_verified_future_review(self):
        result, get_event, conflict, release, _ = self.run_day(
            self.booking(stable_id="stable-id"), [None, None],
        )
        self.assertEqual(result["released"], 1)
        self.assertEqual(result["releasedEventKeys"], ["imported-review:synthetic"])
        self.assertEqual(get_event.call_count, 2)
        conflict.assert_not_called()
        release.assert_called_once()

    def test_regular_id_still_exists_keeps_reservation(self):
        result, _, conflict, release, _ = self.run_day(
            self.booking(stable_id="stable-id"),
            [None, {"id": "stable-id", "isCancelled": False}],
        )
        self.assertEqual(result["needsReview"], 1)
        conflict.assert_called_once()
        release.assert_not_called()

    def test_existing_event_keeps_reservation(self):
        result, _, conflict, release, remember = self.run_day(
            self.booking(stable_id="stable-id"),
            [{"id": "stable-id", "isCancelled": False,
              "start": {"dateTime": "2027-01-15T11:00:00", "timeZone": "UTC"},
              "end": {"dateTime": "2027-01-15T12:00:00", "timeZone": "UTC"}}],
        )
        self.assertEqual(result["released"], 0)
        conflict.assert_not_called()
        release.assert_not_called()
        remember.assert_called_once()

    def test_outlook_move_keeps_old_slot_until_reviewed(self):
        result, _, conflict, release, _ = self.run_day(
            self.booking(stable_id="stable-id"),
            [{"id": "stable-id", "isCancelled": False,
              "start": {"dateTime": "2027-01-15T15:00:00", "timeZone": "UTC"},
              "end": {"dateTime": "2027-01-15T16:00:00", "timeZone": "UTC"}}],
        )
        self.assertEqual(result["needsReview"], 1)
        conflict.assert_called_once()
        release.assert_not_called()

    def test_provider_failure_blocks_availability(self):
        with self.assertRaises(reconciliation.OutlookReconciliationUnavailable):
            self.run_day(
                self.booking(stable_id="stable-id"),
                [reconciliation.OutlookReconciliationUnavailable("Outlook unavailable")],
            )

    def test_explicitly_cancelled_event_can_release_legacy_review(self):
        result, _, conflict, release, _ = self.run_day(
            self.booking(), [{"id": "regular-id", "isCancelled": True}],
        )
        self.assertEqual(result["released"], 1)
        conflict.assert_not_called()
        release.assert_called_once()

    def test_verified_removal_cancels_native_booking_and_review_together(self):
        snapshot = self.booking(stable_id="stable-id")
        snapshot.review_instance_id = "native-review-1"
        snapshot.review_template_id = "template-1"
        snapshot.review_completed_at = None
        snapshot.manager_signed_at = None
        current = SimpleNamespace(**vars(snapshot), save=MagicMock(),
                                  meeting_link="https://example.test/meeting",
                                  graph_web_link="https://example.test/event",
                                  meeting_provider="Microsoft Teams",
                                  last_graph_sync_error="")
        instance = {"id": "native-review-1", "status": "scheduled",
                    "calendar_event_id": 1, "learner_id": 7,
                    "review_template_id": "template-1", "coach_email": "coach@example.test"}
        with patch.object(reconciliation.transaction, "atomic", return_value=nullcontext()), \
                patch.object(CoachCalendarEvent.objects, "select_for_update") as rows, \
                patch("coach_api.views.lock_learner_calendar"), \
                patch("coach_api.reconciliation_links.for_calendar", return_value=None), \
                patch("coach_api.imported_meeting_ownership.required_for_record", return_value=False), \
                patch("curriculum_api.review_management.infrastructure.instance_rows.get_review_instance", return_value=instance), \
                patch("curriculum_api.review_management.application.instance_lifecycle.mark_review_instance_not_scheduled",
                      return_value={"status": "not-scheduled"}) as mark:
            rows.return_value.get.return_value = current
            self.assertTrue(reconciliation._release_removed_review(snapshot))
        mark.assert_called_once()
        self.assertEqual(current.status, CoachCalendarEvent.STATUS_NOT_SCHEDULED)
        self.assertIsNone(current.scheduled_date)
        self.assertEqual(current.graph_event_id, "")
        self.assertEqual(current.graph_immutable_event_id, "")
        current.save.assert_called_once()

    def test_verified_removal_preserves_imported_review_answers(self):
        snapshot = self.booking(stable_id="stable-id")
        snapshot.review_instance_id = ""
        snapshot.review_completed_at = None
        snapshot.manager_signed_at = None
        current = SimpleNamespace(**vars(snapshot), save=MagicMock(),
                                  meeting_link="https://example.test/meeting",
                                  graph_web_link="https://example.test/event",
                                  meeting_provider="Microsoft Teams",
                                  last_graph_sync_error="")
        answers = {"synthetic-question": "draft answer"}
        overlay = SimpleNamespace(status=ImportedReviewInstance.STATUS_SCHEDULED,
                                  completed_at=None, source_review_id=31,
                                  answers=answers, save=MagicMock())
        with patch.object(reconciliation.transaction, "atomic", return_value=nullcontext()), \
                patch.object(CoachCalendarEvent.objects, "select_for_update") as rows, \
                patch.object(ImportedReviewInstance.objects, "select_for_update") as overlays, \
                patch("coach_api.views.lock_learner_calendar"), \
                patch("coach_api.reconciliation_links.for_calendar", return_value=None), \
                patch("coach_api.imported_meeting_ownership.required_for_record", return_value=False), \
                patch("coach_api.review_sources.booking_for_overlay", return_value=current):
            rows.return_value.get.return_value = current
            overlays.return_value.filter.return_value.first.return_value = overlay
            self.assertTrue(reconciliation._release_removed_review(snapshot))
        self.assertEqual(overlay.status, ImportedReviewInstance.STATUS_NOT_SCHEDULED)
        self.assertEqual(overlay.answers, answers)
        overlay.save.assert_called_once_with(update_fields=["status", "updated_at"])
        self.assertEqual(current.status, CoachCalendarEvent.STATUS_NOT_SCHEDULED)

    def test_removed_psp_meeting_preserves_in_progress_plan_and_answers(self):
        snapshot = self.booking(stable_id="stable-id")
        snapshot.review_instance_id = ""
        snapshot.review_completed_at = None
        snapshot.manager_signed_at = None
        current = SimpleNamespace(**vars(snapshot), save=MagicMock(),
                                  meeting_link="https://example.test/meeting",
                                  graph_web_link="https://example.test/event",
                                  meeting_provider="Microsoft Teams",
                                  last_graph_sync_error="")
        answers = {"synthetic-question": "draft answer"}
        overlay = SimpleNamespace(status=ImportedReviewInstance.STATUS_IN_PROGRESS,
                                  completed_at=None, source_review_id=31,
                                  answers=answers, save=MagicMock())
        source = {"learner_id": 7, "aptem_review_id": "synthetic",
                  "review_type": "Personal Support Plan", "status": "In Progress",
                  "completed_date": None}
        with patch.object(reconciliation.transaction, "atomic", return_value=nullcontext()), \
                patch.object(CoachCalendarEvent.objects, "select_for_update") as rows, \
                patch.object(ImportedReviewInstance.objects, "select_for_update") as overlays, \
                patch("coach_api.views.lock_learner_calendar"), \
                patch("coach_api.reconciliation_links.for_calendar", return_value=None), \
                patch("coach_api.imported_meeting_ownership.required_for_record", return_value=False), \
                patch("coach_api.review_sources.booking_for_overlay", return_value=current), \
                patch("coach_api.review_reconciliation.read_source", return_value=source), \
                patch("coach_api.review_rescheduling.previous_bookings", return_value=[]):
            rows.return_value.get.return_value = current
            overlays.return_value.filter.return_value.first.return_value = overlay
            self.assertTrue(reconciliation._release_removed_review(snapshot))
        self.assertEqual(overlay.status, ImportedReviewInstance.STATUS_IN_PROGRESS)
        self.assertEqual(overlay.answers, answers)
        overlay.save.assert_not_called()
        self.assertEqual(current.status, CoachCalendarEvent.STATUS_NOT_SCHEDULED)
        self.assertEqual(current.sync_state, CoachCalendarEvent.SYNC_CANCELLED)
        self.assertIsNone(current.scheduled_date)
        self.assertEqual(current.graph_event_id, "")


def undecorated(view):
    """Return the view body, past the access and HTTP-method decorators.

    Both use ``functools.wraps``; the session identity those decorators
    establish is re-read inside the body through ``authenticated_coach_email``,
    which these tests patch.
    """
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    return view


class OutlookReconcileEndpointTests(SimpleTestCase):
    """The booking dialog waits on this endpoint before it shows any slot."""

    owner = "coach@example.test"

    def call(self, **patches):
        from django.test import RequestFactory

        from . import views

        request = RequestFactory().post(
            "/coach_api/coach/reviews/outlook-reconcile",
            data={"date": "2027-01-15"}, content_type="application/json",
        )

        def refuse_dashboard_loader(_owner_email):
            raise AssertionError(
                "The dashboard caseload loader prefetches KSB, plan and activity "
                "rows; this endpoint must stay on the lean id query."
            )

        with patch.object(views, "authenticated_coach_email", return_value=self.owner), \
                patch.object(views, "fetch_caseload_dashboard_profiles",
                             side_effect=refuse_dashboard_loader), \
                patch.object(views, "fetch_caseload_learner_ids", return_value={7}) as ids, \
                patch.object(reconciliation, "reconcile_owner_day", **patches) as day:
            response = undecorated(views.coach_review_outlook_reconcile)(request)
        return response, ids, day

    def test_counts_are_returned_without_the_dashboard_caseload_loader(self):
        result = {"released": 1, "releasedEventKeys": ["imported-review:synthetic"],
                  "needsReview": 0}
        response, ids, day = self.call(return_value=result)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), result)
        ids.assert_called_once_with(self.owner)
        self.assertEqual(day.call_args.kwargs["allowed_learner_ids"], {7})

    def test_unfinished_outlook_check_is_reported_without_a_server_error(self):
        # A 5xx here is counted as a failing release by the post-deploy error
        # watch even when the deployment itself is healthy.
        response, _ids, _day = self.call(
            side_effect=reconciliation.OutlookReconciliationUnavailable(
                "Outlook could not confirm Review bookings. Retry."),
        )

        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertIs(body["unverified"], True)
        self.assertEqual(body["message"], "Outlook could not confirm Review bookings. Retry.")
        self.assertEqual((body["needsReview"], body["released"], body["releasedEventKeys"]),
                         (0, 0, []))

    def test_unexpected_failure_is_reported_without_a_server_error(self):
        with self.assertLogs("coach_api.views", level="ERROR"):
            response, _ids, _day = self.call(side_effect=RuntimeError("database timeout"))

        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertIs(body["unverified"], True)
        self.assertNotIn("database timeout", json.dumps(body))
