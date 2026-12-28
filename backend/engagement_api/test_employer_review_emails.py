"""Real isolated PostgreSQL claim, identity, grouping and mail regression tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from itertools import count
import os
from threading import Event
import unittest
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command, CommandError
from django.db import connection, connections
from django.utils import timezone

from coach_api.models import ImportedReviewInstance
from learner_api.models import Employer, EnrolmentUser, LearnerProfile, PlacementCoach, PlacementProgramme
from login.models import Invitation, LoginAccount

from . import employer_review_emails as worker
from .management.commands import process_feedback_assignment_emails as assignment_command
from .models import (
    FeedbackAssignmentNotice, FeedbackEmployerReviewDelivery, FeedbackForm, FeedbackResponse,
    FeedbackReviewDelivery,
)


class EmployerReviewMailTests(unittest.TestCase):
    ids = count(80001)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not (connection.vendor == 'postgresql' and getattr(settings, 'ATTENDEE_TEST_ISOLATED', False)
                and connection.settings_dict['HOST'] == '127.0.0.1'
                and connection.settings_dict['NAME'].startswith('lms_attendee_')):
            raise unittest.SkipTest('Requires the disposable attendee PostgreSQL runner')
        cls.enterClassContext(patch.object(ImportedReviewInstance._meta, 'db_table', 'Coach"."coach_imported_review_instance'))
        cls.enterClassContext(patch.object(ImportedReviewInstance._meta.get_field('migrated_template'), 'db_constraint', False))
        with connection.cursor() as cursor:
            cursor.execute('''
                CREATE SCHEMA "Coach";
                CREATE SCHEMA "LMS";
                CREATE TABLE "LMS"."Aptem_users" ("ID" bigint, "Program-Status" text, "ManagerEmail" text);
                CREATE TABLE "LMS".non_active_users ("ID" bigint);
                ALTER TABLE enrolment."Employers" ADD COLUMN "Portal_role" text DEFAULT 'manager';
                ALTER TABLE enrolment."Created_users" ADD COLUMN "Employer_email" text;
                CREATE TABLE "Learner".reviews (id bigint PRIMARY KEY, learner_id bigint, learner_name text,
                    aptem_review_id text UNIQUE, review_type text, review_name text, completed_date timestamptz,
                    status text, review_data jsonb DEFAULT '{}');
                CREATE TABLE "Feedback".review_feedback_outbox
                    (source_review_id bigint PRIMARY KEY, requested_at timestamptz, processed_version int DEFAULT 0);
            ''')
        PlacementCoach.objects.create(pk='employer-fixture-coach', name='Synthetic coach',
                                      email='coach@example.test', status='active')
        PlacementProgramme.objects.get_or_create(pk='employer-fixture', defaults={'name': 'Employer fixture'})
        with connection.schema_editor() as editor:
            editor.create_model(Invitation)
            editor.create_model(ImportedReviewInstance)

    def setUp(self):
        self.start = timezone.now()
        self.enterContext(patch.dict(os.environ, {
            'EMPLOYER_REVIEW_EMAILS_START_AT': self.start.isoformat(),
            'FEEDBACK_ASSIGNMENT_EMAILS_ENABLED': 'false',
            'FRONTEND_URL': 'https://lms.example.test',
        }))
        self.enterContext(patch.object(worker, 'quality_mail_config', return_value={'enabled': True}))
        self.enterContext(patch.object(worker.email_azure, 'is_configured', return_value=True))
        self.mail = self.enterContext(patch.object(worker.email_azure, 'send_mail', return_value=(True, None)))
        self.enterContext(patch('engagement_api.quality_ticket_automation.process_response'))
        self.form = FeedbackForm.objects.create(title='Line manager', form_type='post_progress_review_employer',
                                                status='published', published_at=self.start, created_by='Staff')
        self.addCleanup(FeedbackForm.objects.filter(pk=self.form.pk).update, status='closed')
        self.manager()

    def manager(self):
        self.eid = next(self.ids)
        self.address = f'manager-{self.eid}@example.test'
        Employer.objects.bulk_create([Employer(id=self.eid, first_name='Manager', email=self.address)])
        self.account = LoginAccount.objects.create(subject_type='employer', subject_id=self.eid, role='employer',
                                                   email=self.address, display_name='Manager <Example>')
        self.invite = Invitation.objects.create(account=self.account, email=self.address, token_hash=str(self.eid),
                                                sent_at=self.start, expires_at=self.start + timedelta(days=1))
        self.learner()

    def learner(self, kind='apprenticeship'):
        self.lid = next(self.ids)
        EnrolmentUser._base_manager.bulk_create([
            EnrolmentUser(id=self.lid, programme_id="employer-fixture", employer_id=self.eid, programme_status=' Active ', aptem_id=str(self.lid),
                          learner_type=kind, email=f'learner-{self.lid}@example.test'),
        ])
        LearnerProfile._base_manager.bulk_create([
            LearnerProfile(id=self.lid + 100000, enrolment_id=self.lid, aptem_id=self.lid,
                           learner_type=kind, full_name='Private learner', email=f'learner-{self.lid}@example.test'),
        ])
        self.sql('UPDATE enrolment."Created_users" SET "Employer_email"=%s WHERE id=%s', self.address, self.lid)
        self.sql('INSERT INTO "LMS"."Aptem_users" VALUES (%s,%s,%s)', self.lid, 'Active', self.address)

    def sql(self, statement, *params):
        with connection.cursor() as cursor:
            cursor.execute(statement, params)
            return cursor.fetchall() if cursor.description else None

    def review(self, *, family='Progress Review', name='Review', status='Completed', done=None, overlay=False):
        rid = next(self.ids)
        at = done if done is not None else timezone.now()
        self.sql('''INSERT INTO "Learner".reviews
            (id,learner_id,learner_name,aptem_review_id,review_type,review_name,completed_date,status)
            VALUES (%s,%s,'Private learner',%s,%s,%s,%s,%s)''',
            rid, self.lid + 100000, str(rid), family, name, None if overlay else at, status)
        if overlay:
            ImportedReviewInstance.objects.bulk_create([ImportedReviewInstance(
                event_key=f'imported-review:{rid}', owner_email='coach@example.test', learner_id=self.lid + 100000,
                source_review_id=rid, status='completed', completed_at=at,
            )])
        else:
            self.sql('INSERT INTO "Feedback".review_feedback_outbox VALUES (%s,now(),0)', rid)
        return rid

    def dispatch(self, **kwargs):
        return worker.dispatch_batch(start=self.start, origin='https://lms.example.test', limit=10,
                                     send=True, **kwargs)[1]

    def deliveries(self):
        return FeedbackEmployerReviewDelivery.objects.filter(form=self.form)

    def notices(self):
        return FeedbackAssignmentNotice.objects.filter(kind='employer', subject_id=self.eid)

    def test_unprovisioned_or_unconfirmed_manager_never_claims_a_notice(self):
        self.review()
        self.sql('UPDATE enrolment."Employers" SET "Portal_role"=NULL WHERE id=%s', self.eid)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        # Simulate a fresh install without the external role projection.
        self.sql('ALTER TABLE enrolment."Employers" RENAME COLUMN "Portal_role" TO "Unavailable_role"')
        try:
            with self.assertRaisesRegex(CommandError, 'Employers.Portal_role'):
                call_command('process_feedback_assignment_emails', employers_only=True)
            with self.assertRaisesRegex(ValueError, 'Employers.Portal_role'):
                self.dispatch()
        finally:
            self.sql('ALTER TABLE enrolment."Employers" RENAME COLUMN "Unavailable_role" TO "Portal_role"')
        self.assertFalse(self.deliveries().exists())
        self.assertFalse(self.notices().exists())
        self.mail.assert_not_called()

    def test_preview_no_writes_and_cutoff_and_global_guards(self):
        self.review()
        stdout = StringIO()
        call_command('process_feedback_assignment_emails', '--employers-only', stdout=stdout)
        self.assertIn('"preview"', stdout.getvalue())
        self.assertIn('"eligible_managers": 1', stdout.getvalue())
        self.assertNotIn(self.address, stdout.getvalue())
        self.assertFalse(self.deliveries().exists())
        self.assertFalse(self.notices().exists())
        for value in ('', '2026-01-02T00:00:00', (timezone.now() + timedelta(days=1)).isoformat()):
            with patch.dict(os.environ, EMPLOYER_REVIEW_EMAILS_START_AT=value), self.assertRaises(CommandError):
                call_command('process_feedback_assignment_emails', employers_only=True, send=True)
        with patch.dict(os.environ, FEEDBACK_ASSIGNMENT_EMAILS_ENABLED='true',
                        FEEDBACK_ASSIGNMENT_EMAILS_START_AT=self.start.isoformat()), self.assertRaises(CommandError):
            call_command('process_feedback_assignment_emails', employers_only=True, send=True)
        with self.assertRaises(CommandError):
            call_command('process_feedback_assignment_emails', employers_only=True, watch=True)
        with self.assertRaises(CommandError):
            call_command('process_feedback_assignment_emails', send=True)
        self.mail.assert_not_called()

    def test_existing_worker_polls_only_managers_and_resumes_without_duplicates(self):
        self.review()
        first = self.address
        self.manager()
        self.review()
        other = FeedbackAssignmentNotice.objects.create(
            kind='general', form_id=self.form.pk, source_id=self.form.pk, subject_id=self.lid)
        unrelated = [self.enterContext(patch.object(assignment_command, name)) for name in (
            'sync_module_feedback', 'discover_imported_reviews', 'discover_linked_employers', 'dispatch_notices')]
        output = StringIO()
        with patch.object(assignment_command.time, 'sleep', side_effect=[None, KeyboardInterrupt]) as sleep:
            call_command('process_feedback_assignment_emails', '--employers-only', '--send', '--watch',
                         limit=1, stdout=output)
        self.assertEqual(sleep.call_count, 2)
        sleep.assert_called_with(60)
        call_command('process_feedback_assignment_emails', '--employers-only', '--send', stdout=output)
        self.assertEqual([call.kwargs['to'] for call in self.mail.call_args_list], [first, self.address])
        self.assertNotIn(first, output.getvalue())
        self.assertNotIn(self.address, output.getvalue())
        other.refresh_from_db()
        self.assertEqual(other.state, 'pending')
        for function in unrelated:
            function.assert_not_called()

    def test_general_mode_preserves_its_work_and_does_not_pick_up_manager_retries(self):
        self.review()
        self.mail.return_value = (False, 'graph 429: throttled')
        self.assertEqual(self.dispatch().get('retry'), 1)
        self.notices().update(next_attempt_at=self.start)
        with patch.dict(os.environ, FEEDBACK_ASSIGNMENT_EMAILS_ENABLED='true',
                        FEEDBACK_ASSIGNMENT_EMAILS_START_AT=self.start.isoformat()), \
             patch.object(assignment_command, 'sync_module_feedback') as modules, \
             patch.object(assignment_command, 'discover_imported_reviews', return_value=(0, {})) as reviews, \
             patch.object(assignment_command, 'discover_linked_employers', return_value=(0, {})) as links, \
             patch.object(assignment_command, 'dispatch_employer_reviews') as manager_mail:
            call_command('process_feedback_assignment_emails', send=True, stdout=StringIO())
        modules.assert_called_once()
        reviews.assert_called_once()
        links.assert_called_once()
        manager_mail.assert_not_called()
        self.assertEqual(self.notices().get().state, 'retry')
        self.mail.assert_called_once()

    def test_watch_backs_off_in_both_modes_and_returns_to_fast_polling_when_work_arrives(self):
        for employers_only in (True, False):
            with self.subTest(employers_only=employers_only), \
                    patch.object(assignment_command, 'activation_time', return_value=None if employers_only else self.start), \
                    patch.object(assignment_command, 'sync_module_feedback'), \
                    patch.object(assignment_command, 'discover_imported_reviews', return_value=(0, {'awaiting_identity': 1})), \
                    patch.object(assignment_command, 'discover_linked_employers', return_value=(0, {'pending': 1})), \
                    patch.object(assignment_command, 'dispatch_notices', side_effect=[{'uncertain': 0}] * 4 + [{'sent': 1}]), \
                    patch.object(assignment_command, 'dispatch_employer_reviews', side_effect=[
                        (0, {'eligible_managers': 0, 'uncertain': 0})
                    ] * 4 + [(0, {'eligible_managers': 1, 'sent': 1})]), \
                    patch.object(assignment_command.time, 'monotonic', return_value=0), \
                    patch.object(assignment_command.time, 'sleep', side_effect=[None] * 4 + [KeyboardInterrupt]) as sleep:
                call_command('process_feedback_assignment_emails', employers_only=employers_only, watch=True,
                             send=True, stdout=StringIO())
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [120, 240, 480, 900, 60])
        self.mail.assert_not_called()

    def test_groups_aptem_and_lms_repeats_neither_and_leaves_learner_work_untouched(self):
        rid = self.review()
        self.learner(kind='commercial')
        other = self.review(family='Progress Review (+ Skills Radar)', status='In Progress', overlay=True)
        unrelated = FeedbackAssignmentNotice.objects.create(kind='review', source_id=rid, form_id=self.form.pk,
                                                            subject_id=self.lid)
        self.assertEqual(self.dispatch().get('sent'), 1)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.mail.assert_called_once()
        message = self.mail.call_args.kwargs
        self.assertEqual(message['to'], self.address)
        self.assertTrue(message['save_to_sent'])
        self.assertIn('separate invitation', message['html_body'])
        self.assertIn('cid:', message['html_body'])
        self.assertIn('Manager &lt;Example&gt;', message['html_body'])
        self.assertNotIn('Private learner', message['html_body'])
        self.assertEqual(self.notices().filter(state='sent').count(), 2)
        self.assertEqual(set(self.deliveries().values_list('source_review_id', flat=True)), {rid, other})
        for item in self.deliveries():
            self.assertIn(f'/employers/{self.eid}/feedback/{item.pk}', message['html_body'])
        unrelated.refresh_from_db()
        self.assertEqual(unrelated.state, 'pending')
        self.assertFalse(FeedbackReviewDelivery.objects.filter(source_review_id__in=[rid, other]).exists())
        self.assertEqual(self.sql('SELECT processed_version FROM "Feedback".review_feedback_outbox WHERE source_review_id=%s', rid), [(0,)])

    def test_existing_assignment_and_later_review_keep_two_managers_separate(self):
        first, address = self.eid, self.address
        rid = self.review()
        worker._sync_review_feedback(self.lid, source_review_id=rid, employer=True)
        assigned = self.deliveries().get()
        self.sql('DELETE FROM "Feedback".review_feedback_outbox WHERE source_review_id=%s', rid)
        self.assertFalse(self.notices().exists())
        self.manager()
        self.review()
        self.assertEqual(self.dispatch().get('sent'), 2)
        messages = {call.kwargs['to']: call.kwargs['html_body'] for call in self.mail.call_args_list}
        self.assertIn(f'/employers/{first}/feedback/{assigned.pk}', messages[address])
        self.assertNotIn(f'/employers/{self.eid}/', messages[address])
        self.assertNotIn(f'/employers/{first}/', messages[self.address])
        self.review()
        self.assertEqual(self.dispatch().get('sent'), 1)
        self.assertEqual(self.mail.call_count, 3)
        self.assertEqual(self.mail.call_args.kwargs['to'], self.address)
        self.assertEqual(self.notices().count(), 2)

    def test_conflicting_profile_learner_address_and_ambiguous_aptem_manager_are_held(self):
        self.review()
        self.sql('UPDATE "Learner".learners SET aptem_id=1 WHERE enrolment_id=%s', self.lid)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.sql('UPDATE "Learner".learners SET aptem_id=%s WHERE enrolment_id=%s', self.lid, self.lid)
        self.sql('UPDATE enrolment."Created_users" SET "Email"=%s WHERE id=%s', self.address, self.lid)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.sql('UPDATE enrolment."Created_users" SET "Email"=NULL WHERE id=%s', self.lid)
        self.sql('INSERT INTO "LMS"."Aptem_users" VALUES (%s,%s,%s)', self.lid, 'Active', 'other@example.test')
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.mail.assert_not_called()
        self.assertFalse(self.deliveries().exists())

    def test_rejects_old_future_gateway_incomplete_reopened_unpublished_and_inactive(self):
        self.review(done=self.start - timedelta(seconds=1))
        self.review(done=self.start + timedelta(days=1))
        self.review(name='Gateway Review')
        self.review(family='Monthly Coaching Meeting')
        self.review(status='AwaitingSignature')
        rid = self.review(overlay=True)
        ImportedReviewInstance.objects.filter(source_review_id=rid).update(meeting_intelligence={'reopenCompletedAt': 'earlier'})
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.review()
        self.sql('UPDATE enrolment."Created_users" SET "Programme_status"=%s WHERE id=%s', 'Withdrawn', self.lid)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.sql('UPDATE enrolment."Created_users" SET "Programme_status"=%s WHERE id=%s', 'Active', self.lid)
        FeedbackForm.objects.filter(pk=self.form.pk).update(status='closed')
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.mail.assert_not_called()

    def test_invitation_address_and_owner_rechecked_before_delivery(self):
        self.review()
        for changes in ({'sent_at': None}, {'send_error': 'rejected'}, {'email': 'wrong@example.test'},
                        {'expires_at': self.start}, {'used_at': self.start}):
            Invitation.objects.filter(pk=self.invite.pk).update(**changes)
            self.assertEqual(self.dispatch()['eligible_managers'], 0)
            self.invite.save()
        self.sql('UPDATE "LMS"."Aptem_users" SET "ManagerEmail"=%s WHERE "ID"=%s', 'wrong@example.test', self.lid)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.sql('UPDATE "LMS"."Aptem_users" SET "ManagerEmail"=%s WHERE "ID"=%s', self.address, self.lid)
        self.sql('UPDATE enrolment."Employers" SET "Portal_role"=%s WHERE id=%s', 'director', self.eid)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.sql('UPDATE enrolment."Employers" SET "Portal_role"=%s WHERE id=%s', 'manager', self.eid)
        self.account.password_hash = 'synthetic'
        self.account.save()
        Invitation.objects.filter(pk=self.invite.pk).update(used_at=self.start, expires_at=self.start)
        self.assertEqual(self.dispatch().get('sent'), 1)
        self.assertNotIn('separate invitation', self.mail.call_args.kwargs['html_body'])

    def test_previous_campaign_unknown_and_completed_are_protected(self):
        for state in ('sent', 'uncertain', 'sending', 'pending', 'failed', 'completed'):
            rid = self.review()
            item = FeedbackEmployerReviewDelivery.objects.create(
                source_review_id=rid, form=self.form, learner_id=str(self.lid), employer_id=self.eid,
                employer_email=self.address, aptem_review_id=str(rid), review_type='Progress Review',
                completed_at=self.sql('SELECT completed_date FROM "Learner".reviews WHERE id=%s', rid)[0][0],
                pending_reason='')
            if state == 'completed':
                FeedbackResponse.objects.bulk_create([FeedbackResponse(form=self.form, employer_review_delivery=item,
                                                                       learner_name='Example', status='completed')])
            else:
                FeedbackAssignmentNotice.objects.create(kind='employer', source_id=item.pk, form_id=self.form.pk,
                                                        subject_id=self.eid, state=state, reason='earlier_campaign')
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.mail.assert_not_called()

    def test_explicit_rejection_retries_timeout_does_not(self):
        self.review()
        self.mail.side_effect = [(False, 'graph 429: throttled'), (False, 'timeout')]
        self.assertEqual(self.dispatch().get('retry'), 1)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.notices().update(next_attempt_at=self.start)
        self.assertEqual(self.dispatch().get('uncertain'), 1)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.assertEqual(self.mail.call_count, 2)

    def test_retry_rechecks_contact_and_reports_final_failure(self):
        self.review()
        self.mail.return_value = (False, 'graph 429: throttled')
        self.assertEqual(self.dispatch().get('retry'), 1)
        self.notices().update(next_attempt_at=self.start, attempts=5)
        self.sql('UPDATE enrolment."Created_users" SET "Employer_id"=NULL WHERE id=%s', self.lid)
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.sql('UPDATE enrolment."Created_users" SET "Employer_id"=%s WHERE id=%s', self.eid, self.lid)
        self.assertEqual(self.dispatch().get('failed'), 1)
        self.assertEqual(self.notices().get().state, 'failed')
        self.assertEqual(self.dispatch()['eligible_managers'], 0)
        self.assertEqual(self.mail.call_count, 2)

    def test_concurrent_workers_commit_claim_before_mail(self):
        self.review()
        entered, release = Event(), Event()

        def send(**kwargs):
            entered.set()
            return (release.wait(8), None)

        def run():
            try:
                return self.dispatch()
            finally:
                connections.close_all()

        self.mail.side_effect = send
        with ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(run)
            try:
                self.assertTrue(entered.wait(6))
                self.assertEqual(self.dispatch()['eligible_managers'], 0)
            finally:
                release.set()
            self.assertEqual(first.result(10).get('sent'), 1)
        self.mail.assert_called_once()
