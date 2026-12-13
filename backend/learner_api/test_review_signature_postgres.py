"""Real persisted review evidence; run through the isolated PostgreSQL runner."""
from datetime import date

from django.db import connection
from curriculum_api.catalogue.infrastructure.authoring_storage import update_rows
from curriculum_api.review_management.api.commands import update_review
from curriculum_api.review_management.application.instance_creation import ensure_review_instance
from curriculum_api.review_management.application.instance_reopening import reopen_review_instance_for_editing
from curriculum_api.review_management.application.instance_signatures import record_review_instance_signature
from curriculum_api.review_management.infrastructure.instance_rows import (
    get_review_instance, get_review_instance_signatures,
)
from curriculum_api.review_management.infrastructure.template_rows import get_review_template_row
from .tests_review_scheduling_sync import ReviewSchedulingSyncTestCase, MIRROR_ID, PROGRAMME_ID


class ReviewSignaturePostgresTests(ReviewSchedulingSyncTestCase):
    def awaiting(self):
        self.assertEqual(connection.vendor, 'postgresql')
        template = self.template(name='Signature evidence', type_name='Signature review')
        _, errors = update_review(template['id'], {'signatures': {
            'advisor': True, 'participant': True, 'employer': False, 'referrer': False,
        }}, actor='synthetic')
        self.assertIsNone(errors)
        instance = self.run_patched(lambda: ensure_review_instance(
            get_review_template_row(template['id']), learner_id=MIRROR_ID,
            learner_kind='commercial', programme_id=PROGRAMME_ID,
            occurrence_number=1, target_date=date(2026, 9, 1), actor='synthetic',
        ))
        return update_rows('review_instances', 'id = %s', [instance['id']],
                           {'status': 'awaiting-signature'})[0]

    def sign(self, instance, role, signature='data:image/png;base64,synthetic'):
        return record_review_instance_signature(
            instance, role, signed_by=f'{role}@example.invalid',
            signed_name=role, signature=signature, actor=f'{role}@example.invalid',
        )

    def test_stale_sign_cannot_write_after_persisted_reopen(self):
        instance = self.awaiting()
        self.sign(instance, 'advisor')
        stale = get_review_instance(instance['id'])
        ok, result = reopen_review_instance_for_editing(
            stale, reason_code='correction-required', actor='synthetic',
        )
        self.assertTrue(ok, result)
        with self.assertRaisesRegex(ValueError, 'finished before'):
            self.sign(stale, 'participant')
        self.assertEqual(get_review_instance(instance['id'])['status'], 'in-progress')
        self.assertFalse(any(row['signed_at'] for row in
                             get_review_instance_signatures(instance['id']).values()))

    def test_completed_signatures_and_timestamp_survive_all_resubmissions(self):
        instance = self.awaiting()
        self.sign(instance, 'advisor')
        self.sign(get_review_instance(instance['id']), 'participant')
        completed = get_review_instance(instance['id'])
        self.assertEqual(completed['status'], 'completed')
        before = get_review_instance_signatures(instance['id'])
        for role in ('advisor', 'participant'):
            for signature in ('', 'data:image/png;base64,replaced', before[role]['signature']):
                with self.subTest(role=role, signature=signature):
                    with self.assertRaisesRegex(ValueError, 'cannot be changed'):
                        self.sign(completed, role, signature)
                    self.assertEqual(get_review_instance_signatures(instance['id']), before)
                    self.assertEqual(get_review_instance(instance['id']), completed)
