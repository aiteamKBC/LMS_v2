"""Network-denied, synthetic checks for confirmed lecture delivery."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import importlib
import os
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.db import connection, connections
from django.utils import timezone

from learner_api.models import EnrolmentUser
from login.models import LoginAccount
from . import assignment_notice_worker, lecture_mail, quality_ticket_runtime
from .lecture_attribution import ATTENDANCE
from .models import (FeedbackAssignmentNotice, FeedbackDelivery, FeedbackDeliveryRecipient,
                     FeedbackForm, FeedbackResponse)

ORIGIN = 'https://lms.example.test'


class LectureRuntimeTests(unittest.TestCase):
    def test_deployed_health_check_starts_only_lecture_worker_once_and_no_send_on_import(self):
        with patch.dict(os.environ, {'FRONTEND_URL': ORIGIN, 'FEEDBACK_QUALITY_TICKET_WORKER': 'true',
                                     'ECS_CONTAINER_METADATA_URI_V4': 'test'}), \
                patch.object(quality_ticket_runtime, '_enabled', return_value=True), \
                patch.object(quality_ticket_runtime, 'start_worker') as tickets, \
                patch.object(lecture_mail, '_worker', None), \
                patch.object(lecture_mail.threading, 'Thread') as thread:
            thread.return_value.is_alive.return_value = True
            for _ in range(2):
                quality_ticket_runtime._start_for_path('/health/')
            thread.return_value.start.assert_called_once()
            tickets.assert_not_called()

    def test_loop_continues_approved_work_on_evidence_error_and_closes_connections(self):
        with patch.dict(os.environ, {'FRONTEND_URL': ORIGIN}), \
                patch.object(lecture_mail, 'deployed', side_effect=[True, False]), \
                patch.object(lecture_mail, 'process_pending', side_effect=RuntimeError), \
                patch.object(lecture_mail, 'dispatch', return_value={}) as send, \
                patch.object(lecture_mail, 'connections') as db, patch.object(lecture_mail.time, 'sleep'):
            lecture_mail._loop()
            send.assert_called_once_with(origin=ORIGIN, send=True)
            db.close_all.assert_called_once()


@unittest.skipUnless(getattr(settings, 'ATTENDEE_TEST_ISOLATED', False), 'Disposable PostgreSQL required')
class LectureMailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert (connection.vendor == 'postgresql' and connection.settings_dict['HOST'] == '127.0.0.1'
                and connection.settings_dict['NAME'].startswith('lms_attendee_'))
        for name in ['0022_lecture_attribution', '0023_lecture_mail']:
            migration = importlib.import_module('engagement_api.migrations.' + name)
            for _ in range(2):
                with connection.schema_editor() as editor:
                    migration.install(None, editor)
        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE SCHEMA IF NOT EXISTS curriculum;
                CREATE TABLE curriculum.live_session_occurrences (
                  id text PRIMARY KEY, session_number integer, status text, scheduled_start timestamp,
                  actual_end timestamp, attendance_report_id text);
                CREATE TABLE curriculum.live_session_learner_attendance (
                  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, occurrence_id text, attendance_report_id text,
                  attendance_status text, learner_email text);
                CREATE TABLE enrolment."Staff_users" ("Email" text);
            """)

    def sql(self, statement, *params):
        with connection.cursor() as cursor:
            cursor.execute(statement, params)
            return cursor.fetchone() if cursor.description else None

    def setUp(self):
        self.env = self.enterContext(patch.dict(os.environ, {'FEEDBACK_ASSIGNMENT_EMAILS_ENABLED': 'false'}))
        self.send_mail = self.enterContext(patch.object(lecture_mail.email_azure, 'send_mail', return_value=(True, '')))
        self.enterContext(patch.object(lecture_mail.email_azure, 'is_configured', return_value=True))
        self.enterContext(patch.object(lecture_mail.email_azure, 'brand_logo_attachment', return_value={'logo': True}))
        self.enterContext(patch.object(lecture_mail, 'quality_mail_config', return_value={'test': True}))
        self.start = timezone.now() - timedelta(hours=3)
        self.sql('DELETE FROM "Feedback".lecture_mail_activation')
        self.sql('INSERT INTO "Feedback".lecture_mail_activation(enabled,starts_at,origin) VALUES(true,%s,%s)',
                 self.start, ORIGIN)
        self.form = FeedbackForm.objects.create(title='Lecture', form_type='post_lecture', status='published',
                                                created_by='Synthetic')
        FeedbackForm.objects.filter(pk=self.form.pk).update(created_at=self.start)
        self.key = str(uuid4())
        self.delivery = FeedbackDelivery.objects.create(
            form=self.form, occurrence_key=self.key, module_catalogue_id='shared', attendance_source=ATTENDANCE,
            attendance_reference='report', tutor_name='Cover Tutor', session_title='Wrong Teacher - Session 9',
            starts_at=self.start + timedelta(hours=1), ends_at=self.start + timedelta(hours=2),
            available_at=self.start + timedelta(hours=2))
        self.addCleanup(FeedbackDelivery.objects.filter(pk=self.delivery.pk).update, status='cancelled')
        self.sql("""INSERT INTO "Feedback".lecture_attribution
                    (delivery_id,scheduled_name,state,reason,resolved_name)
                    VALUES(%s,'Wrong Teacher','verified','test','Cover Tutor')""", self.delivery.pk)
        self.sql("""INSERT INTO curriculum.live_session_occurrences VALUES
                 (%s,9,'completed',%s AT TIME ZONE 'UTC',%s AT TIME ZONE 'UTC','report')""",
                 self.key, self.delivery.starts_at, self.delivery.ends_at)
        self.recipient = self.add_learner('apprenticeship')
        self.notices = FeedbackAssignmentNotice.objects.filter(kind='delivery', form_id=self.form.pk)

    def add_learner(self, kind):
        email = uuid4().hex + '@example.test'
        pk = 100000 + self.delivery.pk * 100 + self.delivery.recipients.count()
        EnrolmentUser._base_manager.bulk_create([EnrolmentUser(
            id=pk, username='Synthetic', learner_type=kind, programme_status='Active', email=email)])
        LoginAccount.objects.create(subject_type='learner', role='learner', subject_id=pk,
                                    email=email, is_active=True, password_hash='unused-test-value')
        row = self.sql("""INSERT INTO curriculum.live_session_learner_attendance
            (occurrence_id,attendance_report_id,attendance_status,learner_email)
            VALUES(%s,'report','present',%s) RETURNING id""", self.key, email)
        return FeedbackDeliveryRecipient.objects.create(delivery=self.delivery, learner_id=str(pk),
                                                        learner_name='Synthetic', attendance_reference=str(row[0]))

    def send(self):
        return lecture_mail.dispatch(origin=ORIGIN, send=True)

    def test_delivery_link_and_teacher_for_both_types_without_duplicates_or_other_forms(self):
        self.add_learner('commercial')
        self.assertEqual(lecture_mail.dispatch(origin=ORIGIN), {'eligible': 2})
        self.assertFalse(self.notices.exists())
        self.send_mail.assert_not_called()
        self.assertEqual(self.send()['sent'], 2)
        self.send()
        self.assertEqual(self.send_mail.call_count, 2)
        self.assertEqual(self.notices.filter(state='sent').count(), 2)
        message = self.send_mail.call_args.kwargs
        self.assertIn('Cover Tutor', message['subject'])
        self.assertIn('Session 9', message['html_body'])
        self.assertNotIn('Wrong Teacher', message['html_body'])
        self.assertIn(f'{ORIGIN}/learner/feedback/delivery/{self.delivery.pk}', message['html_body'])
        self.assertTrue(message['save_to_sent'] and message['redact_logs'])

    def test_cutover_origin_pause_and_manual_confirmation(self):
        self.assertEqual(lecture_mail.dispatch(origin='https://other.example.test', send=True), {'disabled': 1})
        self.sql('UPDATE "Feedback".lecture_mail_activation SET starts_at=now()')
        self.send()
        self.sql('UPDATE "Feedback".lecture_mail_activation SET starts_at=%s,enabled=false', self.start)
        self.send()
        self.sql('UPDATE "Feedback".lecture_mail_activation SET enabled=true')
        self.sql("""UPDATE "Feedback".lecture_attribution SET state='review',resolved_name=''
                    WHERE delivery_id=%s""", self.delivery.pk)
        self.send()
        self.send_mail.assert_not_called()
        self.sql("""UPDATE "Feedback".lecture_attribution SET state='confirmed',resolved_name='Cover Tutor',
                    reviewed_by=9 WHERE delivery_id=%s""", self.delivery.pk)
        self.assertEqual(self.send()['sent'], 1)

    def test_attendance_eligibility_and_existing_receipts_rechecked(self):
        for reason in ('inactive', 'staff', 'disabled', 'guest', 'missing', 'absent', 'duplicate',
                       'mismatch', 'revoked', 'expired', 'completed', 'sent', 'uncertain'):
            person = self.add_learner('commercial')
            pk = int(person.learner_id)
            login = LoginAccount.objects.filter(subject_type='learner', subject_id=pk)
            attendance = int(person.attendance_reference)
            if reason == 'inactive':
                self.sql('UPDATE enrolment."Created_users" SET "Programme_status"=%s WHERE id=%s', 'Archived', pk)
            elif reason == 'staff':
                self.sql('INSERT INTO enrolment."Staff_users" VALUES(%s)', login.get().email)
            elif reason == 'disabled':
                login.update(is_active=False)
            elif reason == 'guest':
                person.public_claimed_at = timezone.now()
                person.save()
            elif reason == 'missing':
                login.update(password_hash='')
            elif reason == 'absent':
                self.sql("UPDATE curriculum.live_session_learner_attendance SET attendance_status='absent' WHERE id=%s",
                         attendance)
            elif reason == 'duplicate':
                EnrolmentUser._base_manager.bulk_create([EnrolmentUser(
                    id=pk + 200000, username='Duplicate', learner_type='commercial', email=login.get().email)])
            elif reason == 'mismatch':
                self.sql("UPDATE curriculum.live_session_learner_attendance SET attendance_report_id='other' WHERE id=%s",
                         attendance)
            elif reason == 'revoked':
                person.revoked_at = timezone.now()
                person.save()
            elif reason == 'expired':
                person.due_date = self.start
                person.save()
            elif reason == 'completed':
                FeedbackResponse.objects.create(form=self.form, delivery=self.delivery,
                                                learner_id=str(pk), status='completed')
            else:
                FeedbackAssignmentNotice.objects.create(kind='delivery', source_id=person.pk,
                                                       form_id=self.form.pk, subject_id=pk, state=reason)
        self.assertEqual(self.send()['sent'], 1)
        self.assertEqual(self.notices.get(reason='lecture:accepted').source_id, self.recipient.pk)
        self.send_mail.assert_called_once()

    def test_retry_cannot_escape_to_general_worker_or_resend_after_an_unknown_outcome(self):
        self.send_mail.side_effect = [(False, 'graph 429: limit'), TimeoutError()]
        self.assertEqual(self.send()['retry'], 1)
        self.notices.update(next_attempt_at=self.start)
        self.assertEqual(assignment_notice_worker._send_one(
            self.notices.get().pk, start=self.start, base=ORIGIN, configuration={}), 'busy')
        self.assertEqual(self.send()['uncertain'], 1)
        self.send()
        self.assertEqual(self.send_mail.call_count, 2)

    def test_two_workers_cannot_send_the_same_assignment(self):
        entered, release = Event(), Event()

        def pause(**kwargs):
            entered.set()
            self.assertTrue(release.wait(10))
            return True, ''

        def background():
            try:
                return self.send()
            finally:
                connections.close_all()

        self.send_mail.side_effect = pause
        with ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(background)
            try:
                self.assertTrue(entered.wait(10))
                self.send()
            finally:
                release.set()
            self.assertEqual(first.result(timeout=10)['sent'], 1)
        self.send_mail.assert_called_once()
