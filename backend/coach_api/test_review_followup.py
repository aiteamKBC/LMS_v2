"""Synthetic persistence and authorization checks; no live meetings or learners."""
from copy import deepcopy
from datetime import time, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.utils import timezone

from learner_api.models import LearnerProfile, PlacementCoach
from . import review_followup as followup, views, migrated_completion_views as lifecycle
from .models import CoachCalendarEvent, ImportedReviewInstance, MigratedReviewTemplate, MigratedReviewSignature
from .review_sources import booking_for_overlay, apply_imported_state, ReviewIdentityConflict
from .imported_review_start import start_locked
from .migrated_completion import submit, sign, complete
from .tests_migrated_completion import PNG


class ReviewFollowupTests(TestCase):
    def setUp(self):
        self.old = PlacementCoach.objects.create(id='old', name='Old coach', email='old@example.invalid', status='active')
        self.new = PlacementCoach.objects.create(id='new', name='New coach', email='new@example.invalid', status='active')
        self.profile = LearnerProfile.objects.create(id=81, coach_record=self.new,
            full_name='Synthetic learner', email='learner@example.invalid', learner_type='apprenticeship')
        self.template = MigratedReviewTemplate.objects.create(scope='GLOBAL', programme_key='', review_family='MCM',
            name='Synthetic MCM', is_active=True, definition_json={'sections': [
                {'key': 'discussion', 'title': 'Discussion', 'fields': [
                    {'key': 'answer', 'title': 'Answer', 'aptemType': 1, 'mandatory': True}]}]})
        yesterday = timezone.now().date() - timedelta(days=2)
        self.record = CoachCalendarEvent.objects.create(owner_coach=self.old, learner_profile_id=self.profile.pk,
            event_key='imported-review:SYNTHETIC-7', event_type='mcr', target_date=yesterday,
            scheduled_date=yesterday, scheduled_time=time(10), duration_minutes=60,
            status='scheduled', sync_state='synced', graph_event_id='synthetic-event',
            graph_organizer_email=self.old.email, meeting_link='https://example.invalid/meeting')
        self.source = {'id': 7, 'aptemReviewId': 'SYNTHETIC-7', 'type': 'Monthly Coaching Meeting', 'status': 'Not Scheduled'}
        self.definition = {'canInitialize': True, 'readOnly': True, 'sourceStatus': 'Not Scheduled',
            'historicalReview': self.source, 'instance': {'id': self.record.event_key, 'learnerId': self.profile.pk},
            'template': {'reviewTypeCode': 'aptem_mcm'}, 'migratedProgrammeKey': None}
        self.args = dict(learner_id=81, source_review_id=7, calendar_id=self.record.pk, coach_id=self.new.pk,
                         actor='synthetic-operator', reason='Synthetic requested review follow-up')
        self.enterContext(patch.object(followup, '_same_database', return_value=True))
        self.source_read = self.enterContext(patch.object(followup, '_source_review', return_value=('SYNTHETIC-7', 'Not Scheduled', None)))
        self.enterContext(patch.object(views, 'lock_learner_calendar'))
        self.render_definition = views._imported_review_definition
        self.definition_read = self.enterContext(patch.object(views, '_imported_review_definition', return_value=self.definition))
        self.enterContext(patch('coach_api.identities.coach_for_email', return_value=SimpleNamespace(coach_id=self.new.pk)))
        self.graph = self.enterContext(patch.object(views, 'microsoft_graph_request', side_effect=AssertionError('No Graph operation permitted')))
        self.before = CoachCalendarEvent.objects.values().get(pk=self.record.pk)

    def transfer(self):
        self.assertEqual(followup.transfer_followup(**self.args, apply=True), 'transferred')
        return ImportedReviewInstance.objects.get(source_review_id=7)

    def assert_meeting_preserved(self):
        self.assertEqual(CoachCalendarEvent.objects.values().get(pk=self.record.pk), self.before)
        self.graph.assert_not_called()

    def test_preview_has_no_writes_and_uses_only_selected_learner(self):
        self.assertEqual(followup.transfer_followup(**self.args), 'eligible')
        self.assertFalse(ImportedReviewInstance.objects.exists())
        self.assertEqual(self.definition_read.call_args.kwargs['learners'], [self.profile])
        self.source_read.assert_called_once_with(7, 81)
        self.assert_meeting_preserved()

    def test_apply_and_retry_keep_meeting_and_do_not_start_review(self):
        overlay = self.transfer()
        self.assertEqual(overlay.owner_coach_id, self.new.pk)
        self.assertEqual(overlay.status, 'scheduled')
        self.assertEqual(overlay.answers, {})
        self.assertFalse(overlay.migrated_signatures.exists())
        before = ImportedReviewInstance.objects.values().get(pk=overlay.pk)
        self.assertEqual(followup.transfer_followup(**self.args, apply=True), 'unchanged')
        self.assertEqual(ImportedReviewInstance.objects.values().get(pk=overlay.pk), before)
        self.assertEqual(booking_for_overlay(overlay).pk, self.record.pk)
        self.assert_meeting_preserved()

    def test_existing_work_is_preserved_and_blocks_transfer(self):
        overlay = ImportedReviewInstance.objects.create(owner_coach=self.old, learner_profile_id=81,
            source_review_id=7, event_key=self.record.event_key, answers={'answer': 'Existing answer'})
        before = ImportedReviewInstance.objects.values().get(pk=overlay.pk)
        with self.assertRaisesMessage(ValueError, 'existing working copy'):
            followup.transfer_followup(**self.args, apply=True)
        self.assertEqual(ImportedReviewInstance.objects.values().get(pk=overlay.pk), before)
        self.assert_meeting_preserved()

    def test_invalid_source_assignment_and_future_or_failed_booking_are_rejected(self):
        for field, value in [('coach_id', self.old.pk), ('source_review_id', 99)]:
            with self.subTest(field=field):
                if field == 'source_review_id':
                    self.source_read.return_value = None
                with self.assertRaises(ValueError):
                    followup.transfer_followup(**{**self.args, field: value}, apply=True)
        self.source_read.return_value = ('SYNTHETIC-7', 'Not Scheduled', None)
        for changes in ({'scheduled_date': timezone.now().date() + timedelta(days=2)}, {'sync_state': 'failed'}, {'status': 'cancelled'}):
            with self.subTest(changes=changes):
                original = {key: getattr(self.record, key) for key in changes}
                CoachCalendarEvent.objects.filter(pk=self.record.pk).update(**changes)
                with self.assertRaises(ValueError):
                    followup.transfer_followup(**self.args, apply=True)
                CoachCalendarEvent.objects.filter(pk=self.record.pk).update(**original)
        self.assertFalse(ImportedReviewInstance.objects.exists())

    def test_completed_source_is_never_reopened(self):
        self.source_read.return_value = ('SYNTHETIC-7', 'Completed', None)
        with self.assertRaises(ValueError):
            followup.transfer_followup(**self.args, apply=True)
        self.assertFalse(ImportedReviewInstance.objects.exists())

    def test_transaction_rolls_back_initialized_form_when_provenance_save_fails(self):
        original = ImportedReviewInstance.save
        def fail_on_followup(instance, *args, **kwargs):
            if instance.followup:
                raise ValueError('Synthetic failure')
            return original(instance, *args, **kwargs)
        with patch.object(ImportedReviewInstance, 'save', fail_on_followup), self.assertRaisesMessage(ValueError, 'Synthetic failure'):
            followup.transfer_followup(**self.args, apply=True)
        self.assertFalse(ImportedReviewInstance.objects.exists())
        self.assert_meeting_preserved()

    def test_start_submit_and_sign_preserve_booking_and_real_signer(self):
        overlay = self.transfer()
        self.assertTrue(start_locked(overlay, booking_for_overlay(overlay), 'MCM'))
        self.assertTrue(start_locked(overlay, booking_for_overlay(overlay), 'MCM'))
        submit(overlay, {'answer': 'Coach follow-up answer'})
        lifecycle._mirror_status(overlay)
        account = SimpleNamespace(pk=91, display_name='New coach', email=self.new.email)
        # The real account FK is separately enforced in PostgreSQL; use a real
        # synthetic LoginAccount for signature persistence below.
        from login.models import LoginAccount
        login = LoginAccount.objects.create(id=91, email=self.new.email, role='staff', subject_type='staff', subject_id=91)
        account.pk = login.pk
        sign(overlay, 'advisor', account=account, signature=PNG)
        saved = MigratedReviewSignature.objects.get(overlay=overlay, role='advisor')
        self.assertEqual(saved.signer_email, self.new.email)
        self.assertEqual(saved.signer_account_id, 91)
        participant = LoginAccount.objects.create(id=92, email='learner@example.invalid',
            display_name='Synthetic learner', role='learner', subject_type='learner', subject_id=81)
        sign(overlay, 'participant', account=participant, signature=PNG)
        complete(overlay)
        lifecycle._mirror_status(overlay)
        self.assertEqual(overlay.status, 'completed')
        self.assertIsNotNone(overlay.completed_at)
        self.assert_meeting_preserved()

    def test_changed_booking_or_forged_mapping_does_not_grant_access(self):
        overlay = self.transfer()
        for field, value in [('calendarId', 999), ('sourceReviewId', 999), ('learnerId', 999),
                             ('assignedCoachId', self.old.pk), ('bookingFingerprint', 'bad')]:
            saved = deepcopy(overlay.followup)
            overlay.followup[field] = value
            with self.subTest(field=field), self.assertRaises(ReviewIdentityConflict):
                booking_for_overlay(overlay)
            overlay.followup = saved
        CoachCalendarEvent.objects.filter(pk=self.record.pk).update(graph_event_id='changed')
        with self.assertRaises(ReviewIdentityConflict):
            booking_for_overlay(overlay)

    def test_new_coach_can_write_old_coach_and_reassigned_coach_cannot(self):
        overlay = self.transfer()
        self.assertEqual(views._owned_migrated_overlay(self.new.email, self.definition).pk, overlay.pk)
        self.assertIsNone(views._owned_migrated_overlay(self.old.email, self.definition))
        LearnerProfile.objects.filter(pk=81).update(coach_record=self.old)
        self.assertIsNone(views._owned_migrated_overlay(self.new.email, self.definition))

    def test_review_projection_names_current_coach_without_rewriting_booking(self):
        overlay = self.transfer()
        event = apply_imported_state({'ownerEmail': self.new.email, 'ownerName': self.new.name,
            'sourceStatus': 'Not Scheduled'}, self.record, overlay)
        self.assertEqual(event['coachEmail'], self.new.email)
        self.assertEqual(event['meetingCoachName'], self.old.name)
        self.assertTrue(event['reviewFollowup'])
        self.assert_meeting_preserved()

    def test_missing_or_different_database_never_starts_transaction(self):
        with patch.object(followup, '_same_database', return_value=False), patch.object(followup.transaction, 'atomic') as atomic:
            with self.assertRaises(ValueError):
                followup.transfer_followup(**self.args, apply=True)
        atomic.assert_not_called()

    def test_new_coach_cannot_reschedule_or_rebind_old_meeting(self):
        overlay = self.transfer()
        from .imported_booking_state import verified_meeting
        self.assertFalse(verified_meeting(self.record, owner_email=self.new.email, event_type='mcr'))
        # Follow-up authority does not turn the old appointment into a new
        # coach-owned booking, even though the form can resolve it for signing.
        self.assertTrue(followup.follows_booking(overlay, self.record))
        self.assert_meeting_preserved()

    def test_real_form_definition_exposes_followup_without_booking_controls(self):
        self.transfer()
        source_connection = MagicMock()
        cursor = source_connection.cursor.return_value.__enter__.return_value
        cursor.description = [(key,) for key in ('id', 'learner_id', 'aptem_review_id', 'status')]
        cursor.fetchall.return_value = [(7, 81, 'SYNTHETIC-7', 'Not Scheduled')]
        with patch.object(views, 'connections', {'default': source_connection}), \
                patch.object(views, 'get_learner_db_alias', return_value='default'), \
                patch.object(views, 'resolve_effective_aptem_ids', return_value=({81: 'synthetic'}, set())), \
                patch.object(views, '_sections_by_review', return_value={}), \
                patch.object(views, '_serialize_review', return_value=self.source):
            definition = self.render_definition(self.new.email, self.record.event_key, learners=[self.profile])
        self.assertIsNotNone(definition)
        self.assertTrue(definition['migratedForm'])
        self.assertFalse(definition['readOnly'])
        self.assertTrue(definition['booking']['followupOnly'])
        self.assertTrue(definition['booking']['booked'])
        for flag in ('conflict', 'canBook', 'canAttach', 'canReschedule'):
            self.assertFalse(definition['booking'][flag], flag)
        self.assert_meeting_preserved()

    def test_other_learner_review_is_unaffected(self):
        other = ImportedReviewInstance.objects.create(owner_coach=self.old, learner_profile_id=82,
            source_review_id=8, event_key='imported-review:OTHER', answers={'answer': 'Other learner'})
        before = ImportedReviewInstance.objects.values().get(pk=other.pk)
        self.transfer()
        self.assertEqual(ImportedReviewInstance.objects.values().get(pk=other.pk), before)
