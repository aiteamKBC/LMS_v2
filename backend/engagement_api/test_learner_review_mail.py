"""Run last in the network-isolated attendee PostgreSQL suite."""
from datetime import timedelta
from itertools import count
import unittest
from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.utils import timezone

from learner_api.models import EnrolmentUser, LearnerProfile
from login.models import LoginAccount
from . import learner_review_mail as worker
from .models import FeedbackAssignmentNotice, FeedbackForm, FeedbackResponse, FeedbackReviewDelivery

ORIGIN = 'https://lms.example.test'


class ReviewMailTests(unittest.TestCase):
    ids = count(300001)

    @staticmethod
    def sql(statement, *params):
        with connection.cursor() as cursor:
            cursor.execute(statement, params)

    def setUp(self):
        assert (connection.vendor == 'postgresql' and settings.ATTENDEE_TEST_ISOLATED
                and connection.settings_dict['HOST'] == '127.0.0.1'
                and connection.settings_dict['NAME'].startswith('lms_attendee_'))
        self.now = timezone.now()
        self.sql("""UPDATE "Coach".review_automation SET origin=%s, mail_from=now()-interval '7 days',
            activated_at=now(), next_mail=now()""", ORIGIN)
        self.lid = next(self.ids)
        self.email = f'learner-{self.lid}@example.test'
        EnrolmentUser._base_manager.bulk_create([EnrolmentUser(id=self.lid, programme_status='Active',
            learner_type='apprenticeship', aptem_id=str(self.lid), email=self.email)])
        LearnerProfile._base_manager.bulk_create([LearnerProfile(id=self.lid, enrolment_id=self.lid,
            aptem_id=self.lid, learner_type='apprenticeship', full_name='Synthetic', email=self.email)])
        self.account = LoginAccount.objects.create(subject_type='learner', role='learner', subject_id=self.lid,
            email=self.email, is_active=True, password_hash='synthetic', display_name='Synthetic')
        self.send = self.enterContext(patch.object(worker, '_deliver_mail', return_value=('sent','')))

    def delivery(self, pr=False):
        identifier = next(self.ids)
        family = 'Progress Review' if pr else 'Monthly Coaching Meeting'
        self.sql("""INSERT INTO "Learner".reviews (id,learner_id,aptem_review_id,review_type,review_name,
            completed_date,status) VALUES (%s,%s,%s,%s,'Synthetic',%s,'Completed')""",
            identifier, self.lid, str(identifier), family, self.now)
        form = FeedbackForm.objects.create(title=family,
            form_type='post_progress_review' if pr else 'post_mcm_review', created_by='Staff',
            published_at=self.now-timedelta(days=2), status='published', is_current=True)
        self.addCleanup(FeedbackForm.objects.filter(pk=form.pk).update, status='closed')
        return FeedbackReviewDelivery.objects.create(form=form, learner_id=str(self.lid), learner_name='Synthetic',
            review_type=family, source_review_id=identifier, aptem_review_id=str(identifier), completed_at=self.now)

    def test_discovery_advances_past_full_page_of_blocked_reviews_then_wraps(self):
        first = next(self.ids)
        last = [next(self.ids) for _ in range(20)][-1]
        self.sql("""INSERT INTO "Learner".reviews (id,learner_id,aptem_review_id,review_type,
            review_name,completed_date,status) SELECT n,%s,n::text,'MCM','Synthetic',%s,'Completed'
            FROM generate_series(%s,%s) AS n""", self.lid, self.now, first, last)
        with patch('engagement_api.review_feedback.sync_review_feedback') as sync:
            before = worker._discover(self.now, None)
            self.assertEqual(before, first + 1)
            self.assertEqual(sync.call_count, 20)
            self.assertIsNone(worker._discover(self.now, before))
            sync.assert_called_with(self.lid, source_review_id=first, include_employer=False)
            self.assertEqual(worker._discover(self.now, None), before)
            sync.reset_mock()
            self.assertIsNone(worker._discover(self.now, None, changed=[last]))
            sync.assert_called_once_with(self.lid, source_review_id=last, include_employer=False)

    def test_invalid_address_defers_all_forms_and_rechecks_after_correction(self):
        self.delivery()
        self.delivery(True)
        account = LoginAccount.objects.filter(pk=self.account.pk)
        user = EnrolmentUser._base_manager.filter(pk=self.lid)
        for records in (account, user):
            records.update(email='invalid-address')
        self.assertIn(self.lid, worker.candidates(ORIGIN, limit=100))
        self.assertEqual(worker._send(self.lid, ORIGIN, {}), 'invalid_address')
        self.send.assert_not_called()
        self.assertNotIn(self.lid, worker.candidates(ORIGIN, limit=100))
        deferred = FeedbackAssignmentNotice.objects.filter(kind='review', subject_id=self.lid,
            state='retry', reason=worker.TAG+'invalid_address', attempts=0, next_attempt_at__gt=self.now)
        self.assertEqual(deferred.count(), 2)
        for records in (account, user):
            records.update(email=self.email)
        self.assertEqual(deferred.update(next_attempt_at=self.now), 2)
        self.assertEqual(worker._send(self.lid, ORIGIN, {}), 'sent')
        self.send.assert_called_once()

    def test_grouped_and_idempotent_after_success(self):
        a, b = self.delivery(), self.delivery(True)
        self.assertEqual(worker._send(self.lid, ORIGIN, {}), 'sent')
        self.assertEqual(worker._send(self.lid, ORIGIN, {}), 'unavailable')
        self.send.assert_called_once()
        email, message, _ = self.send.call_args.args
        self.assertEqual(email, self.email)
        for row in (a, b):
            self.assertIn(f'/learner/feedback/review/{row.pk}', message[2])
        self.assertIn('/learner/monthly-coaching', message[2])
        self.assertIn('/learner/progress-reviews', message[2])
        self.assertEqual(FeedbackAssignmentNotice.objects.filter(kind='review',subject_id=self.lid,state='sent').count(),2)

    def test_answered_incomplete_and_expired_do_not_send(self):
        first, second = self.delivery(), self.delivery(True)
        FeedbackResponse.objects.bulk_create([FeedbackResponse(form=first.form, learner_id=str(self.lid),
            review_delivery=first, learner_name='Synthetic', status='completed')])
        self.sql("""UPDATE "Learner".reviews SET status='Scheduled' WHERE id=%s""", second.source_review_id)
        self.assertFalse(worker.candidates(ORIGIN, learner=self.lid))
        self.sql("""UPDATE "Learner".reviews SET status='Completed' WHERE id=%s""", second.source_review_id)
        FeedbackReviewDelivery.objects.filter(pk=second.pk).update(assigned_at=self.now-timedelta(days=8))
        self.assertFalse(worker.candidates(ORIGIN, learner=self.lid))

    def test_wrong_origin_unactivated_account_and_unknown_provider_outcome(self):
        self.delivery()
        self.assertFalse(worker.candidates('https://other.example.test', learner=self.lid))
        LoginAccount.objects.filter(pk=self.account.pk).update(password_hash='')
        self.assertFalse(worker.candidates(ORIGIN, learner=self.lid))
        LoginAccount.objects.filter(pk=self.account.pk).update(password_hash='synthetic')
        self.send.return_value = 'uncertain', 'transport_outcome_unknown'
        self.assertEqual(worker._send(self.lid, ORIGIN, {}), 'uncertain')
        self.assertFalse(worker.candidates(ORIGIN, learner=self.lid))

    def test_owner_provisioned_watermarks_need_no_further_index_ddl(self):
        from importlib import import_module
        from django.db import transaction
        indexes = import_module('engagement_api.migrations.0028_review_change_indexes')
        with transaction.atomic():
            self.sql("""CREATE TABLE IF NOT EXISTS "Feedback".review_feedback_outbox (
                source_review_id bigint PRIMARY KEY, requested_at timestamptz DEFAULT now())""")
            self.sql("""CREATE INDEX review_feedback_requested_at
                ON "Feedback".review_feedback_outbox (requested_at)""")
            with connection.schema_editor() as editor, patch.object(editor, 'execute', wraps=editor.execute) as execute:
                indexes.install(None, editor)
                indexes.install(None, editor)
                ddl = [call.args[0] for call in execute.call_args_list if 'CREATE INDEX' in call.args[0]]
                self.assertEqual(len(ddl), 1)
                self.assertIn('review_delivery_assigned_at', ddl[0])
            transaction.set_rollback(True)

    def test_partial_or_misdirected_watermark_index_is_not_accepted(self):
        from importlib import import_module
        from django.db import transaction
        indexes = import_module('engagement_api.migrations.0028_review_change_indexes')
        for definition in (
            'review_feedback_outbox (requested_at) WHERE requested_at IS NOT NULL',
            'review_feedback_outbox (source_review_id)',
            'feedback_review_deliveries (assigned_at)',
        ):
            with self.subTest(definition=definition), transaction.atomic():
                self.sql("""CREATE TABLE IF NOT EXISTS "Feedback".review_feedback_outbox (
                    source_review_id bigint PRIMARY KEY, requested_at timestamptz DEFAULT now())""")
                self.sql(f'CREATE INDEX review_feedback_requested_at ON "Feedback".{definition}')
                with self.assertRaisesRegex(RuntimeError, 'Incompatible Feedback index'):
                    with connection.schema_editor() as editor:
                        indexes.install(None, editor)
                transaction.set_rollback(True)

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_changes_wake_the_eligible_mail_path_without_consuming_the_shared_outbox(self):
        from importlib import import_module
        from django.db import transaction
        from . import review_mail_clock
        with transaction.atomic(), connection.cursor() as cursor:
            self.sql("""CREATE TABLE IF NOT EXISTS "Feedback".review_feedback_outbox (
                source_review_id bigint PRIMARY KEY,requested_version bigint DEFAULT 1,
                processed_version bigint DEFAULT 0,requested_at timestamptz DEFAULT now())""")
            indexes = import_module('engagement_api.migrations.0028_review_change_indexes')
            with connection.schema_editor() as editor:
                indexes.install(None, editor)
            self.sql("""UPDATE "Coach".review_automation SET last_mail=now(),next_mail=now()+interval '4 hours',
                next_discovery=now()+interval '4 hours'""")
            self.assertIsNone(review_mail_clock.claim(cursor, ORIGIN))
            self.sql("""UPDATE "Coach".review_automation SET last_mail=now()-interval '1 second'""")
            self.sql("""INSERT INTO "Feedback".review_feedback_outbox(source_review_id,requested_at) VALUES(%s,now())""",
                     self.lid)
            claimed = review_mail_clock.claim(cursor, ORIGIN)
            self.assertTrue(claimed[1])
            self.assertEqual(claimed[4], [self.lid])
            self.sql("""UPDATE "Coach".review_automation SET next_discovery=now()+interval '4 hours'""")
            review_mail_clock.finish(claimed[3])
            self.assertIsNone(review_mail_clock.claim(cursor, ORIGIN))
            cursor.execute("""SELECT processed_version FROM "Feedback".review_feedback_outbox
                WHERE source_review_id=%s""", [self.lid])
            self.assertEqual(cursor.fetchone(), (0,))
            self.send.assert_not_called()
            transaction.set_rollback(True)

    @patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true'})
    def test_new_delivery_wakes_idle_clock_and_sends_once(self):
        self.delivery()
        # Let the sender commit its own durable claim in the isolated test database.
        with patch.object(worker, 'quality_mail_config', return_value={'synthetic': True}), \
                patch.object(worker.email_azure, 'is_configured', return_value=True), \
                patch.object(worker.email_azure, 'brand_logo_attachment', return_value=True), \
                patch('engagement_api.review_feedback.sync_review_feedback') as sync:
            self.sql("""CREATE TABLE IF NOT EXISTS "Feedback".review_feedback_outbox (
                source_review_id bigint PRIMARY KEY,requested_at timestamptz DEFAULT now())""")
            self.sql("""UPDATE "Coach".review_automation SET last_mail=now()-interval '1 minute',
                next_mail=now()+interval '4 hours', next_discovery=now()+interval '4 hours'""")
            worker.tick(ORIGIN)
            worker.tick(ORIGIN)
            self.send.assert_called_once()
            sync.assert_not_called()
            self.assertFalse(worker.candidates(ORIGIN, learner=self.lid))

    def test_tick_requires_activation_and_checks_again_before_dispatch(self):
        self.delivery()
        self.sql('UPDATE "Coach".review_automation SET mail_from=NULL')
        with patch.object(worker, 'quality_mail_config', return_value={'synthetic': True}), \
                patch.object(worker.email_azure, 'is_configured', return_value=True), \
                patch.object(worker.email_azure, 'brand_logo_attachment', return_value=True), \
                patch('engagement_api.review_feedback.sync_review_feedback') as sync:
            worker.tick(ORIGIN)
            self.send.assert_not_called()
            self.sql("""UPDATE "Coach".review_automation SET mail_from=now()-interval '7 days'""")
            worker.tick(ORIGIN)
            worker.tick(ORIGIN)
            self.send.assert_called_once()
            self.assertTrue(all(not c.kwargs['include_employer'] for c in sync.call_args_list))
