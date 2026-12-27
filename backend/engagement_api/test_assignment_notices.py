"""Exercise the actual notice queue with isolated records and a fake Graph transport."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone as utc_timezone
from importlib import import_module
import json
import os
from threading import Event as ThreadEvent
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.management import call_command, CommandError
from django.db import DatabaseError, connection, connections, transaction
from django.test import RequestFactory
from django.utils import timezone

from learner_api.models import EnrolmentUser, LearnerProfile, PlacementProgramme
from login.models import LoginAccount

from . import assignment_notice_discovery as discovery, assignment_notice_worker as worker
from . import assignment_notices as notices, attendee_feedback, event_feedback, event_rsvp, feedback, feedback_delivery
from .models import (
    Event, EventRsvpCampaign, EventRsvpRecipient, FeedbackAssignment, FeedbackAssignmentNotice, FeedbackDelivery, FeedbackDeliveryRecipient,
    FeedbackEmployerReviewDelivery, FeedbackEventCampaign, FeedbackEventRecipient, FeedbackForm,
    FeedbackQuestion, FeedbackResponse, FeedbackReviewDelivery, FeedbackSection,
)


class AssignmentNoticeTests(unittest.TestCase):
    def setUp(self):
        assert ((connection.vendor == 'sqlite' and connection.settings_dict['NAME'] == ':memory:')
                or (getattr(settings, 'ATTENDEE_TEST_ISOLATED', False)
                    and connection.settings_dict['HOST'] == '127.0.0.1'
                    and connection.settings_dict['NAME'].startswith('lms_attendee_')))
        FeedbackAssignmentNotice.objects.all().delete()
        self.now = timezone.now()
        self.start = self.now - timedelta(hours=1)
        self.env = self.enterContext(patch.dict(os.environ, {
            'FEEDBACK_ASSIGNMENT_EMAILS_ENABLED': 'true',
            'FEEDBACK_ASSIGNMENT_EMAILS_START_AT': self.start.isoformat(),
        }))
        self.mail = self.enterContext(patch.object(worker.email_azure, 'send_mail', return_value=(True, None)))
        self.enterContext(patch.object(worker.email_azure, 'is_configured', return_value=True))
        self.enterContext(patch('engagement_api.quality_ticket_automation.process_response'))
        staff = SimpleNamespace(role='staff', display_name='Synthetic staff')
        self.enterContext(patch('engagement_api.permissions.authenticate_request', return_value=staff))
        self.form = FeedbackForm.objects.create(title='Synthetic general', status='published', created_by='Staff')
        PlacementProgramme.objects.get_or_create(pk='merge-fixture-programme', defaults={'name': 'Synthetic programme'})
        self.factory = RequestFactory()
        # The disposable database has no audit history tables. Insert only
        # fixture rows here, avoiding learner save signals for test setup.
        EnrolmentUser._base_manager.bulk_create([
            EnrolmentUser(programme_id='merge-fixture-programme', id=8701, username='Test learner A', learner_type='apprenticeship'),
            EnrolmentUser(programme_id='merge-fixture-programme', id=8702, username='Test learner B', learner_type='commercial'),
        ], ignore_conflicts=True)

    def assign(self, *, learner=8701, target_type='learner'):
        request = self.factory.post('/', json.dumps({'targetType': target_type, 'targetIds': [str(learner)]}),
                                    content_type='application/json')
        response = feedback.form_assignments(request, self.form.pk)
        self.assertEqual(response.status_code, 201, response.content)

    def account(self, subject_id, *, role='learner'):
        account, _ = LoginAccount.objects.update_or_create(
            subject_type=role, subject_id=subject_id,
            defaults={'email': f'{role}-{subject_id}@example.test', 'display_name': 'Test recipient', 'role': role},
        )
        return account

    def review_form(self, form_type, *, published_at):
        form = FeedbackForm.objects.create(
            title='Review feedback', form_type=form_type,
            status='published', published_at=published_at, created_by='Staff',
        )
        self.addCleanup(FeedbackForm.objects.filter(pk=form.pk).update, status='closed')
        return form

    def dispatch(self):
        return worker.dispatch_notices(origin='https://lms.example.test', limit=25)

    def review_sources(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Requires disposable local PostgreSQL runner')
        self.enterContext(transaction.atomic())
        self.addCleanup(transaction.set_rollback, True)
        with connection.cursor() as cursor:
            cursor.execute('''CREATE SCHEMA IF NOT EXISTS "Coach";
                CREATE TABLE "Learner".reviews (id bigint PRIMARY KEY, learner_id bigint,
                    aptem_review_id text, status text, completed_date timestamptz);
                CREATE TABLE "Coach".coach_imported_review_instance (source_review_id bigint, learner_id bigint,
                    event_key text, status text, completed_at timestamptz, meeting_intelligence jsonb);''')
        LearnerProfile._base_manager.bulk_create([LearnerProfile(id=9801, enrolment_id=8701, full_name='Synthetic learner')])

    def add_review_source(self, source_id, completed_at, status='Completed'):
        aptem_id = f'synthetic-{source_id}'
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO "Learner".reviews VALUES (%s,9801,%s,%s,%s)',
                           [source_id, aptem_id, status, completed_at])
        return aptem_id

    def recipient_report(self, form, **params):
        response = feedback.form_recipients(self.factory.get('/', params), form.pk)
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)

    def test_feature_disabled_without_explicit_activation(self):
        with self.assertRaisesRegex(CommandError, 'Explicit --send'):
            call_command('process_feedback_assignment_emails')
        self.env['FEEDBACK_ASSIGNMENT_EMAILS_ENABLED'] = 'false'
        self.assign()
        self.assertFalse(FeedbackAssignmentNotice.objects.exists())
        self.assertEqual(self.dispatch(), {'disabled': 1})
        self.env['FEEDBACK_ASSIGNMENT_EMAILS_ENABLED'] = 'true'
        self.env['FEEDBACK_ASSIGNMENT_EMAILS_START_AT'] = '2026-12-14T12:00:00'
        self.assertEqual(self.dispatch(), {'disabled': 1})
        self.mail.assert_not_called()

    def test_general_assign_twice_sends_once_from_the_quality_address(self):
        account = self.account(8701)
        self.assign()
        self.assign()
        self.mail.assert_not_called()
        self.assertEqual(self.dispatch().get('sent'), 1)
        self.assertEqual(self.dispatch().get('sent', 0), 0)
        self.mail.assert_called_once()
        message = self.mail.call_args.kwargs
        self.assertEqual(message['to'], account.email)
        self.assertEqual(message['sender_mailbox'], worker.QUALITY_MAILBOX)
        self.assertEqual(message['reply_to'], worker.QUALITY_MAILBOX)
        self.assertIn(f'https://lms.example.test/learner/feedback/{self.form.pk}', message['html_body'])
        email = self.recipient_report(self.form)['recipients'][0]['assignmentEmail']
        self.assertEqual(email, {'status': 'sent', 'sentAt': FeedbackAssignmentNotice.objects.get().updated_at.isoformat()})

    def test_all_learners_excludes_previous_assignments_and_rolls_back_with_the_save(self):
        prior = FeedbackAssignment.objects.create(form=self.form, target_type='learner', target_id='8701', assigned_by='Staff')
        FeedbackAssignment.objects.filter(pk=prior.pk).update(assigned_at=self.start - timedelta(days=1))
        self.assign()
        self.assertFalse(FeedbackAssignmentNotice.objects.exists())
        with transaction.atomic():
            self.assign(target_type='all_learners')
            self.assertTrue(FeedbackAssignmentNotice.objects.filter(subject_id=8702).exists())
            self.assertFalse(FeedbackAssignmentNotice.objects.filter(subject_id=8701).exists())
            transaction.set_rollback(True)
        self.assertFalse(FeedbackAssignmentNotice.objects.exists())

    def test_prepared_event_only_queues_on_publish_and_ignores_old_assignments(self):
        self.account(8701)
        self.account(8702)
        event = Event.objects.create(title='Synthetic workshop', description='', date='', time='', location='', type='online')
        form = FeedbackForm.objects.create(title='Synthetic post-event', status='published', form_type='post_event', created_by='Staff')
        campaign = FeedbackEventCampaign.objects.create(event=event, form=form, created_by='Staff')
        old = FeedbackEventRecipient.objects.create(event=event, learner_id='8701', attendee_name='Test A', attendee_email='a@example.test')
        new = FeedbackEventRecipient.objects.create(event=event, learner_id='8702', attendee_name='Test B', attendee_email='b@example.test')
        at = self.start - timedelta(days=1)
        FeedbackEventCampaign.objects.filter(pk=campaign.pk).update(created_at=at)
        FeedbackEventRecipient.objects.filter(pk=old.pk).update(created_at=at)
        self.assertFalse(FeedbackAssignmentNotice.objects.exists())
        event_feedback.send_event_invitations(event, [old, new])
        event_feedback.send_event_invitations(event, [new])
        self.assertEqual(list(FeedbackAssignmentNotice.objects.values_list('subject_id', flat=True)), [8702])
        self.assertEqual(self.dispatch().get('sent'), 1)
        self.assertIn(f'/learner/feedback/{form.pk}?eventRecipientId={new.pk}', self.mail.call_args.kwargs['text_body'])

    def test_overlapping_guest_batches_send_once_for_post_event_and_rsvp(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Requires disposable local PostgreSQL runner')
        event = Event.objects.create(title='Synthetic workshop', description='', date='', time='',
                                    location='', type='online')
        post_event = FeedbackEventRecipient.objects.create(
            event=event, attendee_name='Test guest', attendee_email='post-event@example.test',
        )
        form = FeedbackForm.objects.create(title='Synthetic RSVP', form_type='event_rsvp', status='published', created_by='Staff')
        campaign = EventRsvpCampaign.objects.create(event=event, form=form, created_by='Staff')
        rsvp = EventRsvpRecipient.objects.create(
            campaign=campaign, recipient_name='Test guest', recipient_email='rsvp@example.test',
        )
        cases = [(event_feedback.send_event_invitations, event, post_event), (event_rsvp.send_invitations, campaign, rsvp)]
        for send_invites, parent, recipient in cases:
            with self.subTest(send=send_invites.__name__):
                self.mail.reset_mock()
                sending, second_claim, release = ThreadEvent(), ThreadEvent(), ThreadEvent()

                def send_mail(**kwargs):
                    sending.set()
                    if not release.wait(5):
                        raise AssertionError('Test synchronization timed out')
                    return True, None

                def task(second=False):
                    db = connections['default']

                    def record_claim(execute, sql, params, many, context):
                        if second and 'FOR UPDATE' in sql:
                            second_claim.set()
                        return execute(sql, params, many, context)

                    try:
                        with db.execute_wrapper(record_claim):
                            return send_invites(parent, [recipient])
                    finally:
                        db.close()

                self.mail.side_effect = send_mail
                with ThreadPoolExecutor(max_workers=2) as pool:
                    first = pool.submit(task)
                    try:
                        self.assertTrue(sending.wait(5))
                        second = pool.submit(task, True)
                        self.assertTrue(second_claim.wait(5))
                        self.assertEqual(second.result(5), [])
                    finally:
                        release.set()
                    self.assertEqual(len(first.result(5)), 1)
                self.mail.assert_called_once()
                recipient.refresh_from_db()
                self.assertEqual(recipient.invite_status, 'sent')

    def test_automated_history_is_filtered_using_the_source_date(self):
        old = self.start - timedelta(days=1)
        form = self.review_form('post_mcm_review', published_at=old)
        for source_id, date in [(401, old), (402, self.now)]:
            delivery, _ = FeedbackReviewDelivery.objects.update_or_create(source_review_id=source_id, defaults={
                'form': form, 'learner_id': '8701', 'review_type': 'MCM', 'completed_at': date,
            })
            notices.queue_review_delivery(delivery)
        new = FeedbackReviewDelivery.objects.get(source_review_id=402)
        self.assertEqual(list(FeedbackAssignmentNotice.objects.values_list('source_id', flat=True)), [new.pk])

    def test_learner_review_notices_require_completion_on_or_after_publication(self):
        for source_id, form_type in enumerate(('post_mcm_review', 'post_progress_review', 'post_epa_review'), 410):
            with self.subTest(form_type=form_type):
                form = self.review_form(form_type, published_at=self.now)
                delivery = FeedbackReviewDelivery.objects.create(
                    form=form, source_review_id=source_id, learner_id='8701', review_type='Review',
                    completed_at=self.now - timedelta(minutes=10),
                )
                notices.queue_review_delivery(delivery)
                self.assertFalse(FeedbackAssignmentNotice.objects.filter(kind='review', source_id=delivery.pk).exists())

    def test_general_worker_skips_historical_learner_review_notices_and_sends_applicable_ones(self):
        self.review_sources()
        self.account(8701)
        expected_links = set()
        publication = self.now - timedelta(minutes=5)
        for index, form_type in enumerate(('post_mcm_review', 'post_progress_review', 'post_epa_review')):
            form = self.review_form(form_type, published_at=publication)
            old = FeedbackReviewDelivery.objects.create(
                form=form, source_review_id=420 + index, learner_id='8701', review_type='Review',
                completed_at=publication - timedelta(minutes=1),
            )
            FeedbackAssignmentNotice.objects.create(
                kind='review', source_id=old.pk, form_id=form.pk, subject_id=8701, state='retry',
            )
            source_id, completed_at = 430 + index, publication + timedelta(minutes=index)
            valid = FeedbackReviewDelivery.objects.create(
                form=form, source_review_id=source_id, aptem_review_id=self.add_review_source(source_id, completed_at),
                learner_id='8701', review_type='Review', completed_at=completed_at,
            )
            notices.queue_review_delivery(valid)
            expected_links.add(f'https://lms.example.test/learner/feedback/review/{valid.pk}')

        counts = self.dispatch()
        self.assertEqual((counts.get('sent'), counts.get('skipped')), (3, 3))
        self.assertEqual(self.mail.call_count, 3)
        self.assertEqual({call.kwargs['text_body'].splitlines()[-1] for call in self.mail.call_args_list}, expected_links)

    def test_attendee_import_queues_a_new_learner_only_and_uses_their_exact_form(self):
        account = self.account(8701)
        form = FeedbackForm.objects.create(title='Synthetic online event', form_type='attendee_feedback',
                                           status='published', created_by='Staff')
        preview = {'errors': [], 'organizationSupplied': False, 'attendees': [
            {'row': 2, 'email': account.email, 'name': 'Test learner', 'learnerId': '8701', 'organization': ''},
            {'row': 3, 'email': 'guest@example.test', 'name': 'Test guest', 'learnerId': None, 'organization': ''},
        ]}
        self.assertEqual(attendee_feedback.import_attendees(form.pk, preview), 2)
        self.assertEqual(attendee_feedback.import_attendees(form.pk, preview), 0)
        recipient = FeedbackEventRecipient.objects.get(form=form, enrolment_id='8701')
        self.assertEqual(FeedbackAssignmentNotice.objects.get().subject_id, 8701)
        self.assertEqual(self.dispatch().get('sent'), 1)
        self.assertIn(f'/learner/feedback/{form.pk}?eventRecipientId={recipient.pk}', self.mail.call_args.kwargs['text_body'])

    def test_imported_review_discovery_reads_only_recent_pending_source_changes(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Requires disposable local PostgreSQL runner')
        outputs = {'created': 1, 'employerCreated': 1}
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('''CREATE SCHEMA IF NOT EXISTS "Learner";
                CREATE TABLE "Learner".reviews (id bigint PRIMARY KEY, learner_id bigint,
                    completed_date timestamptz, status text);''')
            capture = import_module('engagement_api.migrations.0015_review_feedback_outbox')
            cursor.execute(capture.SQL)
            cursor.execute('''INSERT INTO "Learner".reviews VALUES
                (910, 51, %s, 'Completed'), (911, 51, %s, 'Completed');''', [self.now, self.now])
            cursor.execute('UPDATE "Feedback".review_feedback_outbox SET requested_at = %s WHERE source_review_id = 910',
                           [self.start - timedelta(minutes=1)])
            with patch.object(discovery.LearnerProfile.objects, 'filter'), \
                 patch.object(discovery, 'enrolment_for_review_profile', return_value=SimpleNamespace(pk=8701)), \
                 patch.object(discovery, 'sync_review_feedback', return_value=outputs) as reconcile:
                after, counts = discovery.discover_imported_reviews(start=self.start, after_id=0, limit=25)
                self.assertEqual((after, counts), (0, {'processed': 1}))
                reconcile.assert_called_once_with(8701, source_review_id=911, require_aptem_completed=True)
            cursor.execute('SELECT source_review_id, processed_version FROM "Feedback".review_feedback_outbox ORDER BY 1')
            self.assertEqual(cursor.fetchall(), [(910, 0), (911, 1)])
            transaction.set_rollback(True)

    def test_employer_email_still_sends_at_assignment_time(self):
        self.review_sources()
        self.account(8701, role='employer')
        employer_form = self.review_form('post_progress_review_employer', published_at=self.now)
        aptem_id = self.add_review_source(501, self.now)
        pending, _ = FeedbackEmployerReviewDelivery.objects.update_or_create(source_review_id=501, defaults={
            'form': employer_form, 'learner_id': '8701', 'review_type': 'PR', 'completed_at': self.now, 'aptem_review_id': aptem_id,
            'employer_id': 8701, 'pending_reason': '',
        })
        notices.queue_employer_delivery(pending)
        self.assertEqual(self.dispatch().get('sent'), 1)
        self.assertIn(f'/employers/8701/feedback/{pending.pk}', self.mail.call_args.kwargs['text_body'])

    def test_general_worker_waits_for_actual_review_completion_for_learner_and_employer(self):
        self.review_sources()
        self.account(8701)
        self.account(8702, role='employer')
        aptem_id = self.add_review_source(520, self.now, 'Awaiting Signature')
        learner_form = self.review_form('post_progress_review', published_at=self.now)
        employer_form = self.review_form('post_progress_review_employer', published_at=self.now)
        review = dict(source_review_id=520, aptem_review_id=aptem_id, learner_id='8701',
                      review_type='Progress Review', completed_at=self.now)
        notices.queue_review_delivery(FeedbackReviewDelivery.objects.create(form=learner_form, **review))
        notices.queue_employer_delivery(FeedbackEmployerReviewDelivery.objects.create(
            form=employer_form, employer_id=8702, pending_reason='', **review,
        ))
        self.assertEqual(self.dispatch().get('pending'), 2)
        self.assertEqual(FeedbackAssignmentNotice.objects.filter(reason='review_not_completed', attempts=0).count(), 2)
        self.mail.assert_not_called()

        with connection.cursor() as cursor:
            cursor.execute('''INSERT INTO "Coach".coach_imported_review_instance
                VALUES (520,9801,'imported-review:synthetic-520','completed',%s,'{}')''', [self.now])
        FeedbackAssignmentNotice.objects.update(next_attempt_at=self.now)
        self.assertEqual(self.dispatch().get('sent'), 2)
        self.assertEqual(self.dispatch().get('sent', 0), 0)
        self.assertEqual(self.mail.call_count, 2)

    def test_employer_notice_needs_a_review_completed_since_publication(self):
        for source_id, published_at in ((510, self.now), (511, None)):
            with self.subTest(published_at=published_at):
                form = self.review_form('post_progress_review_employer', published_at=published_at)
                delivery = FeedbackEmployerReviewDelivery.objects.create(
                    form=form, source_review_id=source_id, learner_id='8701', review_type='PR',
                    completed_at=self.now - timedelta(minutes=10), employer_id=8701, pending_reason='',
                )
                notices.queue_employer_delivery(delivery)
                self.assertFalse(FeedbackAssignmentNotice.objects.filter(kind='employer', source_id=delivery.pk).exists())

    def test_general_worker_skips_queued_employer_reviews_completed_before_publication(self):
        self.account(8701, role='employer')
        form = self.review_form('post_progress_review_employer', published_at=self.now)
        for source_id, state in ((512, 'pending'), (513, 'retry')):
            delivery = FeedbackEmployerReviewDelivery.objects.create(
                form=form, source_review_id=source_id, learner_id='8701', review_type='PR',
                completed_at=self.now - timedelta(minutes=10), employer_id=8701, pending_reason='',
            )
            FeedbackAssignmentNotice.objects.create(
                kind='employer', source_id=delivery.pk, form_id=form.pk, subject_id=8701, state=state,
            )

        self.assertEqual(self.dispatch().get('skipped'), 2)
        self.assertEqual(FeedbackAssignmentNotice.objects.filter(kind='employer', state='skipped').count(), 2)
        self.mail.assert_not_called()

    def use_lecture_notices(self):
        self.start = datetime(2026, 10, 1, tzinfo=utc_timezone.utc)
        self.env['FEEDBACK_ASSIGNMENT_EMAILS_START_AT'] = self.start.isoformat()
        self.clock = self.enterContext(patch.object(timezone, 'now', return_value=self.start))
        self.lecture_form = FeedbackForm.objects.create(title='Synthetic lecture feedback', form_type='post_lecture',
                                                        delivery_scope='all_modules', status='published', created_by='Staff')

    def lecture(self, title, *, day, subject_id=8701, learner_flag=None, ends_hour=16):
        starts_at = datetime(2026, 10, day, 15, tzinfo=utc_timezone.utc)
        ends_at = starts_at.replace(hour=ends_hour)
        self.clock.return_value = starts_at
        delivery = FeedbackDelivery.objects.create(
            form=self.lecture_form, occurrence_key=f'notice-lecture-{self.lecture_form.pk}-{title}',
            module_catalogue_id='test-module', session_title=title, starts_at=starts_at, ends_at=ends_at,
            available_at=starts_at,  # A legacy early open must still wait for the lecture to finish.
        )
        recipient = FeedbackDeliveryRecipient.objects.create(
            delivery=delivery, learner_id=str(subject_id), learner_name='Test',
            revoked_at=ends_at if learner_flag == 'revoked' else None,
        )
        if learner_flag == 'completed':
            FeedbackResponse.objects.create(form=self.lecture_form, delivery=delivery,
                                            learner_id=str(subject_id), status='completed')
        notices.queue_delivery_recipient(recipient, delivery, ends_at)
        FeedbackAssignmentNotice.objects.filter(kind='delivery', source_id=recipient.pk).update(next_attempt_at=starts_at)
        return delivery

    def test_each_lecture_sends_separately_after_its_end(self):
        self.use_lecture_notices()
        self.account(8701)
        first = self.lecture('Web design & research', day=2)

        self.assertEqual(self.dispatch().get('pending'), 1)
        self.mail.assert_not_called()
        before = self.recipient_report(self.lecture_form, deliveryId=first.pk)['recipients'][0]
        self.assertEqual(before['assignmentEmail'], {'status': 'pending', 'sentAt': None})
        self.clock.return_value = first.ends_at
        self.assertEqual(self.dispatch().get('sent'), 1)
        first_email = self.mail.call_args.kwargs
        self.assertIn('Web design &amp; research', first_email['html_body'])
        self.assertIn(f'/learner/feedback/delivery/{first.pk}', first_email['text_body'])
        row = self.recipient_report(self.lecture_form, deliveryId=first.pk)['recipients'][0]
        self.assertEqual(row['assignmentEmail'], {'status': 'sent', 'sentAt': first.ends_at.isoformat()})

        second = self.lecture('Writing for the web', day=10)  # Saturday in the same month.
        self.clock.return_value = second.ends_at
        self.assertEqual(self.dispatch().get('sent'), 1)
        second_email = self.mail.call_args.kwargs
        self.assertIn('Writing for the web', second_email['subject'])
        self.assertIn(f'/learner/feedback/delivery/{second.pk}', second_email['text_body'])
        self.assertNotIn(f'/learner/feedback/delivery/{first.pk}\n', second_email['text_body'] + '\n')
        self.assertEqual(second_email['to'], first_email['to'])
        self.assertEqual(self.dispatch().get('sent', 0), 0)
        self.assertEqual(self.mail.call_count, 2)

    def test_attendance_must_be_finalized_and_reconciliation_only_queues_attendees_once(self):
        self.use_lecture_notices()
        self.account(8701)
        self.account(8702)
        section = FeedbackSection.objects.create(form=self.lecture_form, title='Lecture feedback')
        FeedbackQuestion.objects.create(section=section, question_type='rating', question_text='Rate this lecture')
        occurrence = feedback_delivery.LectureOccurrence(
            key=f'finalized-lecture-{self.lecture_form.pk}', module_catalogue_id='test-module', title='Attended session',
            starts_at=self.start + timedelta(days=2, hours=14), ends_at=self.start + timedelta(days=2, hours=15),
        )
        self.clock.return_value = occurrence.ends_at
        attendees = [feedback_delivery.Attendee(learner_id='8702')]
        with self.assertRaisesRegex(ValueError, 'must be finalized'):
            feedback_delivery.sync_post_lecture_feedback(occurrence, attendees)
        self.assertFalse(FeedbackAssignmentNotice.objects.exists())
        for _ in range(2):
            feedback_delivery.sync_post_lecture_feedback(occurrence, attendees, attendance_finalized=True)
        notice = FeedbackAssignmentNotice.objects.get()
        self.assertEqual(notice.subject_id, 8702)
        FeedbackAssignmentNotice.objects.update(next_attempt_at=self.clock.return_value)
        self.assertEqual(self.dispatch().get('sent'), 1)
        self.assertEqual(self.mail.call_args.kwargs['to'], 'learner-8702@example.test')

    def test_lecture_email_skips_completed_revoked_and_pre_activation_assignments(self):
        self.use_lecture_notices()
        self.account(8701)
        self.env['FEEDBACK_ASSIGNMENT_EMAILS_START_AT'] = (self.start + timedelta(days=2)).isoformat()
        self.lecture('Before activation', day=2)
        self.lecture('Already completed lecture', day=7, learner_flag='completed')
        revoked = self.lecture('Revoked lecture attendance', day=10, learner_flag='revoked')
        self.clock.return_value = revoked.ends_at
        self.assertEqual(self.dispatch().get('skipped'), 2)
        self.mail.assert_not_called()

    def test_lecture_email_status_is_staff_only_and_matches_the_exact_assignment(self):
        self.use_lecture_notices()
        delivery = self.lecture('Scoped lecture', day=2)
        unnotified = FeedbackDeliveryRecipient.objects.create(delivery=delivery, learner_id='8702', learner_name='Test B')
        notices.queue_notice('delivery', unnotified.pk, self.lecture_form.pk, 8701)
        FeedbackAssignmentNotice.objects.filter(source_id=unnotified.pk).update(state='sent')
        request = self.factory.get('/')
        response = feedback.form_recipients(request, self.lecture_form.pk)
        self.assertEqual(response.status_code, 200)
        rows = {row['learnerId']: row for row in json.loads(response.content)['recipients']}
        self.assertEqual(rows['8701']['assignmentEmail'], {'status': 'pending', 'sentAt': None})
        self.assertEqual(rows['8702']['assignmentEmail'], {'status': 'not_sent', 'sentAt': None})
        self.assertNotIn('_assignmentEmailKey', rows['8701'])
        self.assign()
        self.assertEqual(self.recipient_report(self.form)['recipients'][0]['assignmentEmail'], {'status': 'pending', 'sentAt': None})
        with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='learner')):
            self.assertEqual(feedback.form_recipients(request, self.lecture_form.pk).status_code, 403)

    def test_unavailable_outbox_keeps_the_lecture_recipient_list_visible(self):
        self.use_lecture_notices()
        self.lecture('Synthetic reporting outage', day=5)
        with patch.object(FeedbackAssignmentNotice.objects, 'filter', side_effect=DatabaseError):
            response = feedback.form_recipients(self.factory.get('/'), self.lecture_form.pk)
        self.assertEqual(response.status_code, 200)
        row = json.loads(response.content)['recipients'][0]
        self.assertEqual(row['assignmentEmail'], {'status': 'unavailable', 'sentAt': None})

    def test_module_forms_read_their_individual_delivery_statuses(self):
        with patch.object(feedback, 'run_sync'):
            for form_type in ('mid_module', 'end_module'):
                with self.subTest(form_type=form_type):
                    form = FeedbackForm.objects.create(title=form_type, form_type=form_type, status='published', created_by='Staff')
                    delivery = FeedbackDelivery.objects.create(form=form, occurrence_key=f'status-module-{form.pk}',
                        module_catalogue_id='module-test', attendance_source='module_dates', available_at=self.now)
                    recipient = FeedbackDeliveryRecipient.objects.create(delivery=delivery, learner_id='8702', available_at=self.now)
                    notices.queue_delivery_recipient(recipient, delivery, self.now)
                    FeedbackAssignmentNotice.objects.filter(source_id=recipient.pk, kind='delivery').update(state='retry')
                    self.assertEqual(self.recipient_report(form)['recipients'][0]['assignmentEmail'], {'status': 'retry', 'sentAt': None})
        self.mail.assert_not_called()

    def test_review_email_status_is_visible_in_all_review_reports_and_uses_employer_identity(self):
        sent_at = self.now.isoformat()
        expected = {'status': 'sent', 'sentAt': sent_at}
        for index, form_type in enumerate(('post_mcm_review', 'post_progress_review', 'post_epa_review'), 780):
            with self.subTest(form_type=form_type):
                form = self.review_form(form_type, published_at=self.start)
                delivery = FeedbackReviewDelivery.objects.create(form=form, source_review_id=index,
                    learner_id='8701', review_type='Review', completed_at=self.now)
                notices.queue_review_delivery(delivery)
                FeedbackAssignmentNotice.objects.filter(source_id=delivery.pk, kind='review').update(state='sent', updated_at=self.now)
                self.assertEqual(self.recipient_report(form)['recipients'][0]['assignmentEmail'], expected)
                if form_type == 'post_mcm_review':
                    by_coach = self.recipient_report(form, groupBy='coach', coach='unassigned')['learners'][0]['reviews'][0]
                    day = delivery.assigned_at.astimezone(ZoneInfo('Europe/London')).date().isoformat()
                    by_day = self.recipient_report(form, groupBy='day', period='custom', day=day, **{'from': day, 'to': day})['assignments'][0]
                    self.assertEqual(by_coach['assignmentEmail'], expected)
                    self.assertEqual(by_day['assignmentEmail'], expected)
                    self.assertNotIn('_assignmentEmailKey', by_coach)
                    self.assertNotIn('_assignmentEmailKey', by_day)

        form = self.review_form('post_progress_review_employer', published_at=self.start)
        employer = FeedbackEmployerReviewDelivery.objects.create(form=form, source_review_id=792,
            learner_id='8701', review_type='Review', completed_at=self.now, employer_id=6380, pending_reason='')
        notices.queue_employer_delivery(employer)
        FeedbackAssignmentNotice.objects.filter(source_id=employer.pk, kind='employer').update(state='sent', updated_at=self.now)
        self.assertEqual(self.recipient_report(form)['recipients'][0]['assignmentEmail'], expected)

    def test_event_reports_use_guest_invitation_receipts_and_lms_notice_states_separately(self):
        event = Event.objects.create(title='Synthetic event', description='', date='', time='', location='', type='online')
        for form_type, uses_event in (('post_event', True), ('attendee_feedback', False)):
            with self.subTest(form_type=form_type):
                form = FeedbackForm.objects.create(title=form_type, form_type=form_type, status='published', created_by='Staff')
                scope = {'event': event} if uses_event else {'form': form}
                if uses_event:
                    FeedbackEventCampaign.objects.create(event=event, form=form, created_by='Staff')
                learner = FeedbackEventRecipient.objects.create(**scope, learner_id='8701', attendee_name='LMS learner',
                    attendee_email='learner@example.test', invite_status='sent', invitation_sent_at=self.now)
                FeedbackEventRecipient.objects.create(**scope, attendee_name='Confirmed guest',
                    attendee_email='guest@example.test', invite_status='sent', invitation_sent_at=self.now)
                FeedbackEventRecipient.objects.create(**scope, attendee_name='Failed guest',
                    attendee_email='failed@example.test', invite_status='failed')
                rows = {row['learnerName']: row['assignmentEmail'] for row in self.recipient_report(form)['recipients']}
                self.assertEqual(rows['LMS learner'], {'status': 'not_sent', 'sentAt': None})
                self.assertEqual(rows['Confirmed guest'], {'status': 'sent', 'sentAt': self.now.isoformat()})
                self.assertEqual(rows['Failed guest'], {'status': 'failed', 'sentAt': None})
                notices.queue_notice('event' if uses_event else 'attendee', learner.pk, form.pk, 8701)
                rows = {row['learnerName']: row['assignmentEmail'] for row in self.recipient_report(form)['recipients']}
                self.assertEqual(rows['LMS learner'], {'status': 'pending', 'sentAt': None})

    def test_rsvp_roster_enables_assigned_count_and_reports_sent_invitation_for_a_learner(self):
        event = Event.objects.create(title='Synthetic RSVP', description='', date='', time='', location='', type='online')
        form = FeedbackForm.objects.create(title='RSVP form', form_type='event_rsvp', status='published', created_by='Staff')
        campaign = EventRsvpCampaign.objects.create(event=event, form=form, created_by='Staff')
        EventRsvpRecipient.objects.create(campaign=campaign, recipient_name='RSVP learner', recipient_email='rsvp@example.test',
            learner_id='8701', invite_status='sent', invitation_sent_at=self.now)
        EventRsvpRecipient.objects.create(campaign=campaign, recipient_name='Revoked RSVP', recipient_email='revoked@example.test',
            invite_status='sent', invitation_sent_at=self.now, revoked_at=self.now)
        with patch.object(feedback, 'run_sync'):
            listed = json.loads(feedback.forms_collection(self.factory.get('/')).content)['forms']
        self.assertEqual(next(item for item in listed if item['id'] == form.pk)['assignedCount'], 1)
        self.assertEqual(feedback.form_dict(form)['assignedCount'], 1)
        row, = self.recipient_report(form)['recipients']
        self.assertEqual(row['sourceTitle'], event.title)
        self.assertEqual(row['assignmentEmail'], {'status': 'sent', 'sentAt': self.now.isoformat()})

    def test_lecture_retry_keeps_the_same_link_and_unknown_outcome_never_resends(self):
        self.use_lecture_notices()
        self.account(8701)
        lecture = self.lecture('Retry lecture', day=4)
        self.clock.return_value = lecture.ends_at
        self.mail.return_value = (False, 'graph 429: retry later')
        self.assertEqual(self.dispatch().get('retry'), 1)
        first_link = self.mail.call_args.kwargs['text_body']
        self.assertEqual(self.dispatch().get('sent', 0), 0)
        self.clock.return_value += timedelta(minutes=5)
        self.mail.return_value = (False, 'timed out')
        self.assertEqual(self.dispatch().get('uncertain'), 1)
        self.assertEqual(self.mail.call_args.kwargs['text_body'], first_link)
        self.clock.return_value += timedelta(days=1)
        self.assertEqual(self.dispatch().get('sent', 0), 0)
        self.assertEqual(self.mail.call_count, 2)

    def test_concurrent_workers_claim_only_one_email_per_learner_lecture(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Requires disposable local PostgreSQL runner')
        self.use_lecture_notices()
        self.account(8701)
        lecture = self.lecture('Concurrent lecture', day=8)
        self.clock.return_value = lecture.ends_at
        entered, release = ThreadEvent(), ThreadEvent()

        def send(**kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError('The second worker did not finish in time.')
            return True, None

        def dispatch_from_thread():
            try:
                return self.dispatch()
            finally:
                connections.close_all()

        self.mail.side_effect = send
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(dispatch_from_thread)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.dispatch().get('sent', 0), 0)
            finally:
                release.set()
            self.assertEqual(first.result(5).get('sent'), 1)
        self.mail.assert_called_once()

    def test_provider_rejection_retries_but_uncertain_outcomes_do_not(self):
        self.account(8701)
        self.assign()
        self.mail.return_value = (False, 'graph 429: service details')
        self.assertEqual(self.dispatch().get('retry'), 1)
        self.assertEqual(FeedbackAssignmentNotice.objects.get().reason, 'graph_429')
        FeedbackAssignmentNotice.objects.update(next_attempt_at=self.now)
        self.mail.return_value = (False, 'timed out')
        self.assertEqual(self.dispatch().get('uncertain'), 1)
        self.assertEqual(self.dispatch().get('sent', 0), 0)
        self.assertEqual(self.mail.call_count, 2)
