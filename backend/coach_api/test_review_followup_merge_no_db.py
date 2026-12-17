"""Follow-up ownership and immutable meetings survive the Coach module split."""
from datetime import date, time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from coach_api import imported_review_start, migrated_completion_views, review_followup, review_sources, views
from coach_api.calendar_booking.application import reservations


class FollowupModuleMergeTests(SimpleTestCase):
    def setUp(self):
        self.calendar = SimpleNamespace(
            pk=8, event_key='imported-review:synthetic-7', learner_profile_id=41,
            owner_coach_id='old', owner_email='old@example.invalid', event_type='mcr',
            review_instance_id='', review_template_id='', status='scheduled', sync_state='synced',
            graph_event_id='synthetic-event', graph_organizer_email='old@example.invalid',
            meeting_link='https://example.invalid/meeting', graph_web_link='',
            scheduled_date=date(2026, 10, 20), scheduled_time=time(10), duration_minutes=60,
            save=Mock(),
        )
        self.overlay = SimpleNamespace(
            pk=3, event_key=self.calendar.event_key, learner_profile_id=41, source_review_id=7,
            owner_coach_id='new', owner_email='new@example.invalid', status='scheduled',
            completed_at=None, template_snapshot={'sections': [{'id': 'synthetic'}]},
            save=Mock(), migrated_signatures=Mock(),
        )
        self.overlay.migrated_signatures.exists.return_value = False
        self.overlay.followup = {
            'version': 1, 'calendarId': 8, 'sourceReviewId': 7, 'learnerId': 41,
            'assignedCoachId': 'new', 'originalCoachId': 'old',
            'bookingFingerprint': review_followup.booking_fingerprint(self.calendar),
        }
        self.definition = {
            'instance': {'id': self.overlay.event_key, 'learnerId': 41},
            'historicalReview': {'id': 7},
        }

    def owned(self, *, assigned=True, conflict=False):
        with patch.object(reservations.ImportedReviewInstance.objects, 'filter') as overlays, \
                patch.object(reservations.LearnerProfile.objects, 'filter') as profiles, \
                patch.object(review_sources, 'booking_for_overlay', return_value=self.calendar) as booking:
            overlays.return_value.first.return_value = self.overlay
            profiles.return_value.exists.return_value = assigned
            if conflict:
                booking.side_effect = review_sources.ReviewIdentityConflict('Synthetic conflict')
            result = views._owned_migrated_overlay('new@example.invalid', self.definition)
            profiles.assert_called_once_with(pk=41, coach_id='new')
            return result

    def test_current_assigned_coach_retains_followup_access_through_facade(self):
        self.assertIs(views._owned_migrated_overlay, reservations._owned_migrated_overlay)
        self.assertIs(self.owned(), self.overlay)

    def test_reassigned_learner_revokes_followup_access(self):
        self.assertIsNone(self.owned(assigned=False))

    def test_changed_booking_revokes_followup_access(self):
        self.calendar.graph_event_id = 'replacement-event'
        self.assertIsNone(self.owned())

    def test_ambiguous_booking_revokes_followup_access(self):
        self.assertIsNone(self.owned(conflict=True))

    def resolve_booking(self):
        with patch('coach_api.models.CoachCalendarEvent.objects.filter') as records, \
                patch('coach_api.reconciliation_links.active_links') as links:
            records.return_value.__getitem__.return_value = [self.calendar]
            links.return_value.select_related.return_value.first.return_value = None
            return review_sources.booking_for_overlay(self.overlay)

    def test_moved_source_resolves_original_coachs_verified_booking(self):
        self.assertIs(self.resolve_booking(), self.calendar)

    def test_moved_source_rejects_another_learners_booking(self):
        self.calendar.learner_profile_id = 42
        with self.assertRaises(review_sources.ReviewIdentityConflict):
            self.resolve_booking()

    def test_start_updates_followup_without_changing_original_meeting(self):
        with patch.object(review_followup, 'refresh_followup') as refresh:
            self.assertTrue(imported_review_start.start_locked(self.overlay, self.calendar, 'MCM'))
        self.assertEqual(self.overlay.status, 'in-progress')
        self.overlay.save.assert_called_once_with(update_fields=['status', 'updated_at'])
        self.assertEqual(self.calendar.status, 'scheduled')
        self.calendar.save.assert_not_called()
        refresh.assert_called_once_with(self.overlay)

    def test_completion_preserves_original_meeting(self):
        self.overlay.status = 'completed'
        with patch.object(migrated_completion_views, 'booking_for_overlay', return_value=self.calendar), \
                patch.object(review_followup, 'refresh_followup') as refresh, \
                patch('coach_api.models.CoachCalendarEvent.objects.filter') as meetings:
            migrated_completion_views._mirror_status(self.overlay)
        meetings.assert_not_called()
        self.calendar.save.assert_not_called()
        refresh.assert_called_once_with(self.overlay)

    def test_ordinary_review_keeps_its_calendar_status_update(self):
        self.overlay.followup = {}
        self.overlay.status = 'awaiting-signature'
        with patch.object(migrated_completion_views, 'booking_for_overlay', return_value=self.calendar), \
                patch.object(review_followup, 'refresh_followup') as refresh, \
                patch('coach_api.models.CoachCalendarEvent.objects.filter') as meetings:
            migrated_completion_views._mirror_status(self.overlay)
        meetings.assert_called_once_with(pk=self.calendar.pk)
        meetings.return_value.update.assert_called_once_with(status='awaiting-signature')
        refresh.assert_not_called()
