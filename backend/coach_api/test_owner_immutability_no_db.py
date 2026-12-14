"""Canonical-owner guards on private SQLite rows; no remote database or Graph."""
from unittest import TestCase
from unittest.mock import Mock, patch

from . import models, review_handover, test_domain_identity_sqlite as fixtures


class OwnerImmutabilityTests(TestCase):
    setUp = fixtures.DomainIdentitySqliteTests.setUp

    def attendance(self):
        return models.CoachManualAttendance.objects.using('default').create(
            owner_email='coach@example.invalid', enrolment_id=77, learner_profile_id=12,
            session_date='2026-11-01', session_title='Synthetic session', module_name='Module',
            status='present', created_by='coach@example.invalid')

    def assert_original_owner(self, record):
        self.assertEqual(models.CoachManualAttendance.objects.using('default')
                         .values_list('owner_coach_id', flat=True).get(pk=record.pk), self.first.hex)

    def test_direct_and_compatibility_owner_changes_fail_without_writes(self):
        record = self.attendance()
        for field, value in (('owner_coach_id', self.second.hex), ('owner_email', 'other@example.invalid')):
            with self.subTest(field=field):
                loaded = models.CoachManualAttendance.objects.using('default').get(pk=record.pk)
                setattr(loaded, field, value)
                with self.assertRaisesRegex(ValueError, 'owner cannot be changed'):
                    loaded.save(using='default')
                self.assert_original_owner(record)

    def test_deferred_owner_cannot_hide_reassignment(self):
        record = self.attendance()
        loaded = models.CoachManualAttendance.objects.using('default').only('id').get(pk=record.pk)
        loaded.owner_coach_id = self.second.hex
        with self.assertRaisesRegex(ValueError, 'owner cannot be changed'):
            loaded.save(using='default', update_fields=['owner_coach'])
        self.assert_original_owner(record)

    def test_queryset_and_bulk_updates_cannot_bypass_owner_guard(self):
        record = self.attendance()
        query = models.CoachManualAttendance.objects.using('default').filter(pk=record.pk)
        for fields in ({'owner_coach_id': self.second.hex}, {'owner_email': 'other@example.invalid'}):
            with self.subTest(fields=tuple(fields)):
                with self.assertRaisesRegex(ValueError, 'owner cannot be changed'):
                    query.update(**fields)
                self.assert_original_owner(record)
        record.owner_coach_id = self.second.hex
        with self.assertRaisesRegex(ValueError, 'owner cannot be changed'):
            query.bulk_update([record], ['owner_coach'])
        self.assert_original_owner(record)

    def test_same_owner_and_unrelated_partial_updates_remain_supported(self):
        record = self.attendance()
        query = models.CoachManualAttendance.objects.using('default').filter(pk=record.pk)
        self.assertEqual(query.update(owner_email='coach@example.invalid', status='absent'), 1)
        loaded = query.get()
        loaded.session_title = 'Updated synthetic session'
        loaded.save(using='default', update_fields=['session_title'])
        self.assert_original_owner(record)
        self.assertEqual(query.get().status, 'absent')
        self.assertEqual(query.get().session_title, 'Updated synthetic session')

    def test_all_non_handover_models_reject_loaded_owner_change(self):
        for model in (models.ReviewBookingReschedule, models.ImportedMeetingOwnership,
                      models.CoachAbsenceReport, models.CoachManualAttendance,
                      models.CoachAttendanceSourceAdjustment, models.CoachCalendarColorPreference):
            with self.subTest(model=model.__name__):
                record = model.from_db('default', ['id', 'owner_coach_id'], [1, self.first.hex])
                record.owner_coach_id = self.second.hex
                with patch('django.db.models.Model.save') as save:
                    with self.assertRaisesRegex(ValueError, 'owner cannot be changed'):
                        record.save(using='default')
                save.assert_not_called()

    def test_review_handover_preserves_historical_booked_and_signed_snapshots(self):
        source = {'id': 91, 'learner_id': 12, 'aptemReviewId': 'synthetic', 'type': 'Progress Review'}
        overlay = models.ImportedReviewInstance(owner_coach_id=self.first.hex, learner_profile_id=12,
            source_review_id=91, event_key='imported-review:synthetic', status='in-progress',
            template_snapshot={'sections': [{'key': 'synthetic'}]})
        with patch.object(overlay, 'save') as save:
            self.assertEqual(review_handover.transfer_locked(overlay, {**source, 'status': 'completed'}, None,
                                                            'other@example.invalid'), 'historical')
            self.assertEqual(review_handover.transfer_locked(overlay, source, object(),
                                                            'other@example.invalid'), 'booking_handover_required')
            for altered in ({**source, 'id': 92}, {**source, 'learner_id': 77}):
                self.assertEqual(review_handover.transfer_locked(overlay, altered, None,
                                                                'other@example.invalid'), 'source_association_conflict')
            with patch.object(type(overlay), 'migrated_signatures') as signatures, \
                 patch.object(review_handover.MigratedReviewDocument.objects, 'filter') as documents:
                signatures.values_list.return_value = []
                documents.return_value.exists.return_value = True
                self.assertEqual(review_handover.transfer_locked(overlay, source, None,
                                                                'other@example.invalid'), 'signed_snapshot_handover_required')
            save.assert_not_called()
        self.assertEqual(overlay.owner_coach_id, self.first.hex)
