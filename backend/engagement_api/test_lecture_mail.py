"""Network-denied, synthetic checks for confirmed lecture delivery."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import importlib
import json
import os
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.db import connection, connections
from django.utils import timezone

from learner_api.models import EnrolmentUser
from login.models import LoginAccount
from . import assignment_notice_worker, lecture_attribution, lecture_clock, lecture_mail, lecture_reviews, quality_ticket_runtime
from .lecture_attribution import ATTENDANCE
from .models import (FeedbackAssignmentNotice, FeedbackDelivery, FeedbackDeliveryRecipient,
                     FeedbackForm, FeedbackResponse)
from .test_lecture_attribution import evidence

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
                patch.object(lecture_clock, 'claim', return_value='legacy'), \
                patch('coach_api.graph_wakeup.Listener'), \
                patch('engagement_api.learner_review_mail.tick'), \
                patch.object(lecture_mail.threading, 'Event') as wake, \
                patch.object(lecture_mail, 'process_pending', side_effect=RuntimeError), \
                patch.object(lecture_mail, 'dispatch', return_value={}) as send, \
                patch.object(lecture_mail, 'connections') as db:
            lecture_mail._loop()
            send.assert_called_once_with(origin=ORIGIN, send=True)
            db.close_all.assert_called_once()
            wake.return_value.wait.assert_called_once_with(30)

    def test_waits_for_saved_deadline_even_without_wake_signals(self):
        for mode, delay in (('idle', 600), ('standby', 420), ('active', 60)):
            with self.subTest(mode=mode), patch.dict(os.environ, {'FRONTEND_URL': ORIGIN}), \
                    patch('coach_api.graph_wakeup.Listener') as listener, \
                    patch('engagement_api.learner_review_mail.tick') as review, \
                    patch.object(lecture_mail, 'deployed', side_effect=[True, False]), \
                    patch.object(lecture_mail.threading, 'Event') as wake, \
                    patch.object(lecture_clock, 'claim', return_value=mode), \
                    patch.object(lecture_clock, 'idle_delay', return_value=delay), \
                    patch.object(lecture_clock, 'finish') as finish, \
                    patch.object(lecture_mail, 'process_pending'), \
                    patch.object(lecture_mail, 'dispatch', return_value={}) as send, \
                    patch.object(lecture_mail, 'connections'):
                listener.return_value.start.return_value.connected.is_set.return_value = False
                lecture_mail._loop()
                listener.assert_called_once_with(mail=wake.return_value.set)
                wake.return_value.wait.assert_called_once_with(delay)
                self.assertEqual(review.call_count, int(mode != 'standby'))
                self.assertEqual(send.call_count, int(mode == 'active'))
                self.assertEqual(finish.call_count, int(mode == 'active'))

    def test_idle_delay_aligns_recovery_checks_and_respects_earlier_work(self):
        for row, standby, expected in (
            ((28800, 3720, 100), False, 10680), ((28800, 3720, 100), True, 10680),
            ((1200, 3720, None), False, 1200), ((45, 1920, None), False, 45),
            ((0, 1920, 100), False, 30), ((0, 1920, 100), True, 100), (None, False, 30),
        ):
            with self.subTest(row=row), patch.object(lecture_clock, 'connection') as db:
                db.cursor.return_value.__enter__.return_value.fetchone.return_value = row
                self.assertEqual(lecture_clock.idle_delay(standby=standby), expected)

    def test_idle_worker_keeps_short_retry_if_learner_mail_check_fails(self):
        with patch.dict(os.environ, {'FRONTEND_URL': ORIGIN}), \
                patch('coach_api.graph_wakeup.Listener'), \
                patch('engagement_api.learner_review_mail.tick', side_effect=RuntimeError), \
                patch.object(lecture_mail, 'deployed', side_effect=[True, False]), \
                patch.object(lecture_mail.threading, 'Event') as wake, \
                patch.object(lecture_clock, 'claim', return_value='idle'), \
                patch.object(lecture_clock, 'idle_delay') as idle, \
                patch.object(lecture_mail, 'connections'):
            lecture_mail._loop()
            idle.assert_not_called()
            wake.return_value.wait.assert_called_once_with(30)


@unittest.skipUnless(getattr(settings, 'ATTENDEE_TEST_ISOLATED', False), 'Disposable PostgreSQL required')
class LectureMailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert (connection.vendor == 'postgresql' and connection.settings_dict['HOST'] == '127.0.0.1'
                and connection.settings_dict['NAME'].startswith('lms_attendee_'))
        for name in ['0022_lecture_attribution', '0023_lecture_mail', '0024_lecture_speaker_aliases',
                     '0025_lecture_events', '0026_lecture_visitors']:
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
                  attendance_status text, learner_email text, learner_name text);
                CREATE TABLE enrolment."Staff_users" ("Email" text, "Username" text);
                CREATE TABLE curriculum.live_session_attendance (id text, occurrence_id text, raw_data jsonb);
                CREATE TABLE curriculum.live_session_artifacts (
                    id text, occurrence_id text, artifact_type text, created_datetime timestamptz,
                    end_datetime timestamptz, content_correlation_id text, call_id text, metadata jsonb);
                CREATE TABLE curriculum.live_session_attendance_aliases (alias_email text);
                CREATE TABLE curriculum.live_session_attendance_identity_links (occurrence_id text, attendance_row_id text);
                CREATE TABLE curriculum.live_session_attendance_identity_rules (
                    active boolean, identity_kind text, identity_value text, module_catalogue_id text);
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
            id=pk, programme_id='lecture-fixture', username='Synthetic', learner_type=kind, programme_status='Active', email=email)])
        LoginAccount.objects.create(subject_type='learner', role='learner', subject_id=pk,
                                    email=email, is_active=True, password_hash='unused-test-value')
        row = self.sql("""INSERT INTO curriculum.live_session_learner_attendance
            (occurrence_id,attendance_report_id,attendance_status,learner_email)
            VALUES(%s,'report','present',%s) RETURNING id""", self.key, email)
        return FeedbackDeliveryRecipient.objects.create(delivery=self.delivery, enrolment_id=str(pk),
                                                        learner_name='Synthetic', attendance_reference=str(row[0]))

    def send(self):
        return lecture_mail.dispatch(origin=ORIGIN, send=True)

    def test_new_evidence_wakes_only_pending_scoped_lectures(self):
        from django.db import transaction
        self.enterContext(transaction.atomic())
        self.addCleanup(transaction.set_rollback, True)
        with patch.dict(os.environ, LMS_GRAPH_RECONCILE='true'), \
                patch.object(lecture_attribution, '_wake_matcher') as wake:
            for state in ('verified', 'review', 'pending'):
                self.sql("""UPDATE "Feedback".lecture_attribution SET state=%s, resolved_name=%s,
                    next_check_at=now()+interval '6 hours' WHERE delivery_id=%s""",
                    state, 'Cover Tutor' if state == 'verified' else '', self.delivery.pk)
                lecture_attribution.evidence_refreshed([-1])
                wake.assert_not_called()
                lecture_attribution.evidence_refreshed([self.delivery.pk])
                if state == 'pending':
                    lecture_attribution.evidence_refreshed([self.delivery.pk])
                    wake.assert_called_once_with()
                else:
                    wake.assert_not_called()

    def visiting_session(self):
        records, parts, _ = evidence()
        self.delivery.group_id = str(uuid4())
        self.delivery.tutor_name = ''
        self.delivery.save(update_fields=['group_id', 'tutor_name'])
        self.sql("""UPDATE "Feedback".lecture_attribution SET state='pending', reason='awaiting_evidence',
            resolved_name='', next_check_at=now() WHERE delivery_id=%s""", self.delivery.pk)
        presenter = records[1]
        presenter.update(emailAddress=uuid4().hex + '@example.test', attendanceReportId='report')
        presenter['identity'].update(id=str(uuid4()), tenantId=str(uuid4()))
        self.sql('INSERT INTO curriculum.live_session_attendance VALUES (%s,%s,%s)',
                 'speaker', self.key, json.dumps(presenter))
        for part in parts:
            self.sql("""INSERT INTO curriculum.live_session_artifacts VALUES
                (%s,%s,%s,%s,%s,'part',NULL,%s)""", str(part['id']), self.key, part['artifact_type'],
                part['created_datetime'], part['end_datetime'], json.dumps(part['metadata']))
        return presenter

    def review_choices(self, directory, reason):
        self.enterContext(patch.object(lecture_reviews, 'teaching_directory', return_value=directory))
        self.sql("""UPDATE "Feedback".lecture_attribution SET state='review',reason=%s,next_check_at=NULL
                    WHERE delivery_id=%s""", reason, self.delivery.pk)
        queue = json.loads(lecture_reviews._queue().content)
        row = next(r for r in queue['lectures'] if r['id'] == self.delivery.pk)
        return row['speakers'], {'deliveryId': row['id'], 'revision': row['revision']}

    def test_review_visiting_speaker_scopes_keys_and_rechecks_identity_before_confirming(self):
        presenter = self.visiting_session()
        speakers, params = self.review_choices({}, 'teaching_identity_unverified')
        self.assertEqual(len(speakers), 1)
        self.assertTrue(speakers[0]['visiting'])
        self.assertNotIn(presenter['emailAddress'], json.dumps(speakers))
        self.assertNotIn(presenter['identity']['id'], json.dumps(speakers))
        self.assertFalse(self.sql('SELECT 1 FROM "Feedback".lecture_visitors WHERE group_id=%s',
                                  self.delivery.group_id))
        body = {**params, 'speakerKey': speakers[0]['key']}
        actor = SimpleNamespace(pk=8)

        def confirm(**changes):
            return lecture_reviews._confirm({**body, **changes}, actor).status_code

        self.assertEqual(confirm(staffId=1), 400)
        self.assertEqual(confirm(speakerKey='f' * 64), 409)
        self.assertEqual(confirm(revision=body['revision'] + 1), 409)
        self.assertEqual(confirm(deliveryId=body['deliveryId'] + 100000), 404)
        # The same presenter and report cannot authorise a different delivery.
        self.delivery.refresh_from_db()
        self.delivery.pk += 100000
        self.assertNotIn(body['speakerKey'], lecture_reviews._speaker_choices(
            self.delivery, body['revision'], 'teaching_identity_unverified', {}))
        self.delivery.pk = body['deliveryId']
        self.sql("""UPDATE curriculum.live_session_attendance SET raw_data=raw_data-'emailAddress'
                    WHERE occurrence_id=%s""", self.key)
        self.assertEqual(confirm(), 409)
        self.sql('UPDATE curriculum.live_session_attendance SET raw_data=%s WHERE occurrence_id=%s',
                 json.dumps(presenter), self.key)
        self.assertEqual(confirm(), 200)
        self.assertEqual(confirm(), 409)
        self.assertEqual(self.sql("""SELECT state,reason,resolved_name,reviewed_by FROM "Feedback".lecture_attribution
            WHERE delivery_id=%s""", self.delivery.pk), ('confirmed', 'visiting_lecturer', 'Teacher Two', 8))
        self.assertEqual(self.sql('SELECT source_delivery_id FROM "Feedback".lecture_visitors WHERE group_id=%s',
                                  self.delivery.group_id), (self.delivery.pk,))
        self.send_mail.assert_not_called()
        self.assertEqual(self.send()['sent'], 1)
        self.send()
        self.send_mail.assert_called_once()

    def test_review_shared_staff_name_never_selects_or_creates_a_staff_record(self):
        presenter = self.visiting_session()
        owners = {21: 'Teacher Two', 22: 'Teacher Two'}
        speakers, params = self.review_choices({presenter['emailAddress']: owners}, 'staff_identity_ambiguous')
        self.assertEqual(len(speakers), 1)
        self.assertFalse(speakers[0]['visiting'])
        body = {**params, 'speakerKey': speakers[0]['key']}
        actor = SimpleNamespace(pk=8)
        with patch.dict(owners, {22: 'Different Name'}):
            self.assertEqual(lecture_reviews._confirm(body, actor).status_code, 409)
        self.assertEqual(lecture_reviews._confirm(body, actor).status_code, 200)
        self.assertEqual(self.sql("""SELECT state,reason,resolved_name FROM "Feedback".lecture_attribution
            WHERE delivery_id=%s""", self.delivery.pk), ('confirmed', 'shared_teaching_label', 'Teacher Two'))
        self.assertFalse(self.sql('SELECT 1 FROM "Feedback".lecture_visitors WHERE group_id=%s',
                                  self.delivery.group_id))

    def test_review_keeps_staff_directory_and_old_confirmation_when_speaker_lookup_fails(self):
        self.visiting_session()
        self.sql("""UPDATE "Feedback".lecture_attribution SET state='review',next_check_at=NULL
                    WHERE delivery_id=%s""", self.delivery.pk)
        with patch.object(lecture_reviews, 'teaching_directory', return_value={'staff@example.test': {17: 'Tutor'}}), \
                patch.object(lecture_reviews, 'evidence', side_effect=ValueError):
            queue = json.loads(lecture_reviews._queue().content)
            row = next(r for r in queue['lectures'] if r['id'] == self.delivery.pk)
            self.assertTrue(row['speakersUnavailable'])
            self.assertNotIn('speakers', row)
            self.assertEqual(queue['teachers'], [{'id': 17, 'name': 'Tutor'}])
            result = lecture_reviews._confirm(dict(deliveryId=row['id'], revision=row['revision'], staffId=17),
                                              SimpleNamespace(pk=8))
            self.assertEqual(result.status_code, 200)

    def test_visiting_presenter_auto_verifies_and_sends_once_without_creating_a_login(self):
        presenter = self.visiting_session()
        self.assertEqual(lecture_attribution.resolve(self.delivery.pk, {}), 'verified')
        self.assertEqual(lecture_attribution.resolve(self.delivery.pk, {}), 'skipped')
        self.assertFalse(LoginAccount.objects.filter(email=presenter['emailAddress']).exists())
        self.assertEqual(self.send()['sent'], 1)
        self.send()
        self.send_mail.assert_called_once()
        self.assertIn('Teacher Two', self.send_mail.call_args.kwargs['subject'])
        self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".lecture_visitors WHERE group_id=%s',
                                  self.delivery.group_id), (1,))

    def test_visiting_lecturer_group_label_survives_rename_but_not_rebinding_or_cancellation(self):
        presenter = self.visiting_session()
        self.assertEqual(lecture_attribution.resolve(self.delivery.pk, {}), 'verified')
        presenter['identity']['displayName'] = 'New Name'
        self.sql('UPDATE curriculum.live_session_attendance SET raw_data=%s WHERE occurrence_id=%s',
                 json.dumps(presenter), self.key)
        self.sql("""UPDATE curriculum.live_session_artifacts SET metadata=replace(metadata::text,
                 'Teacher Two','New Name')::jsonb WHERE occurrence_id=%s""", self.key)

        def another(group, expected):
            key = str(uuid4())
            self.sql("""INSERT INTO curriculum.live_session_occurrences
                SELECT %s,10,status,scheduled_start,actual_end,attendance_report_id
                FROM curriculum.live_session_occurrences WHERE id=%s""", key, self.key)
            self.sql("""INSERT INTO curriculum.live_session_attendance SELECT %s,%s,raw_data
                FROM curriculum.live_session_attendance WHERE occurrence_id=%s""", str(uuid4()), key, self.key)
            self.sql("""INSERT INTO curriculum.live_session_artifacts
                SELECT id,%s,artifact_type,created_datetime,end_datetime,content_correlation_id,call_id,metadata
                FROM curriculum.live_session_artifacts WHERE occurrence_id=%s""", key, self.key)
            delivery = FeedbackDelivery.objects.create(form=self.form, occurrence_key=key,
                module_catalogue_id='shared', attendance_source=ATTENDANCE, attendance_reference='report',
                group_id=group, available_at=timezone.now(), starts_at=self.delivery.starts_at)
            self.addCleanup(FeedbackDelivery.objects.filter(pk=delivery.pk).update, status='cancelled')
            lecture_attribution.enqueue(delivery, '')
            self.assertEqual(lecture_attribution.resolve(delivery.pk, {}), 'verified' if expected else 'review')
            delivery.refresh_from_db()
            self.assertEqual(delivery.tutor_name, expected)

        another(self.delivery.group_id, 'Teacher Two')
        another(str(uuid4()), 'New Name')
        with patch.dict(presenter, {'emailAddress': uuid4().hex + '@example.test'}):
            self.sql('UPDATE curriculum.live_session_attendance SET raw_data=%s WHERE occurrence_id=%s',
                     json.dumps(presenter), self.key)
            another(self.delivery.group_id, '')
        with patch.dict(presenter['identity'], {'tenantId': str(uuid4())}):
            self.sql('UPDATE curriculum.live_session_attendance SET raw_data=%s WHERE occurrence_id=%s',
                     json.dumps(presenter), self.key)
            another(self.delivery.group_id, '')
        self.sql('UPDATE curriculum.live_session_attendance SET raw_data=%s WHERE occurrence_id=%s',
                 json.dumps(presenter), self.key)
        FeedbackDelivery.objects.filter(pk=self.delivery.pk).update(status='cancelled')
        another(self.delivery.group_id, '')

    def test_visiting_presenter_rejects_learners_aliases_and_non_teaching_staff(self):
        presenter = self.visiting_session()
        for source in ['learner', 'alias', 'staff', 'rule', 'linked']:
            with self.subTest(source=source):
                address = uuid4().hex + '@example.test'
                if source == 'learner':
                    address = LoginAccount.objects.get(subject_type='learner', subject_id=int(self.recipient.enrolment_id)).email
                elif source == 'alias':
                    self.sql('INSERT INTO curriculum.live_session_attendance_aliases VALUES(%s)', address)
                elif source == 'staff':
                    self.sql('INSERT INTO enrolment."Staff_users" ("Email") VALUES(%s)', address)
                elif source == 'rule':
                    self.sql("""INSERT INTO curriculum.live_session_attendance_identity_rules
                        VALUES(true,'email',%s,'shared')""", address)
                else:
                    self.sql('INSERT INTO curriculum.live_session_attendance_identity_links VALUES(%s,%s)',
                             self.key, 'speaker')
                presenter['emailAddress'] = address
                self.sql('UPDATE curriculum.live_session_attendance SET raw_data=%s WHERE occurrence_id=%s',
                         json.dumps(presenter), self.key)
                self.sql('UPDATE "Feedback".lecture_attribution SET next_check_at=now() WHERE delivery_id=%s',
                         self.delivery.pk)
                self.assertEqual(lecture_attribution.resolve(self.delivery.pk, {}), 'review')
        self.send()
        self.send_mail.assert_not_called()
        self.assertEqual(self.sql('SELECT count(*) FROM "Feedback".lecture_visitors WHERE group_id=%s',
                                  self.delivery.group_id), (0,))

    def test_visiting_path_preserves_staff_mismatch_review_and_existing_decisions(self):
        presenter = self.visiting_session()
        staff = {presenter['emailAddress']: {22: 'Staff Member'}}
        with patch.object(lecture_attribution, 'visiting_speakers', side_effect=AssertionError):
            self.assertEqual(lecture_attribution.resolve(self.delivery.pk, staff), 'review')
            self.assertEqual(self.sql('SELECT reason FROM "Feedback".lecture_attribution WHERE delivery_id=%s',
                                      self.delivery.pk), ('staff_name_mismatch',))
            self.sql("""UPDATE "Feedback".lecture_attribution SET state='confirmed', reviewed_by=6,
                resolved_name='Staff Member', next_check_at=now() WHERE delivery_id=%s""", self.delivery.pk)
            self.assertEqual(lecture_attribution.resolve(self.delivery.pk, {}), 'skipped')

    def test_visiting_path_stays_off_before_migration_and_for_missing_group(self):
        self.visiting_session()
        self.sql('ALTER TABLE "Feedback".lecture_visitors RENAME TO lecture_visitors_pending')
        try:
            self.assertEqual(lecture_attribution.resolve(self.delivery.pk, {}), 'review')
        finally:
            self.sql('ALTER TABLE "Feedback".lecture_visitors_pending RENAME TO lecture_visitors')
        FeedbackDelivery.objects.filter(pk=self.delivery.pk).update(group_id='')
        self.sql('UPDATE "Feedback".lecture_attribution SET next_check_at=now() WHERE delivery_id=%s',
                 self.delivery.pk)
        self.assertEqual(lecture_attribution.resolve(self.delivery.pk, {}), 'review')
        self.send()
        self.send_mail.assert_not_called()

    def test_visiting_attendee_or_organizer_is_not_an_external_presenter(self):
        presenter = self.visiting_session()
        for role in ['Attendee', 'Organizer', 'CoOrganizer']:
            presenter['role'] = role
            self.sql('UPDATE curriculum.live_session_attendance SET raw_data=%s WHERE occurrence_id=%s',
                     json.dumps(presenter), self.key)
            self.sql('UPDATE "Feedback".lecture_attribution SET next_check_at=now() WHERE delivery_id=%s',
                     self.delivery.pk)
            self.assertEqual(lecture_attribution.resolve(self.delivery.pk, {}), 'review')
        self.send()
        self.send_mail.assert_not_called()

    def test_one_mail_owner_and_transactional_wake(self):
        self.assertEqual(lecture_clock.claim(uuid4()), 'legacy')
        self.sql('UPDATE "Feedback".lecture_runtime SET mail_on=true, next_mail=now()')
        self.addCleanup(self.sql, 'UPDATE "Feedback".lecture_runtime SET mail_on=false, mail_owner=NULL')
        owner = uuid4()
        self.assertEqual(lecture_clock.claim(owner), 'active')
        self.assertEqual(lecture_clock.claim(uuid4()), 'standby')
        lecture_clock.finish(owner, {})
        self.assertEqual(lecture_clock.claim(owner), 'idle')
        self.sql("""UPDATE "Feedback".lecture_attribution SET next_check_at=next_check_at
                    WHERE state='verified'""")
        self.assertEqual(lecture_clock.claim(owner), 'active')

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
            pk = int(person.enrolment_id)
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
                    id=pk + 200000, programme_id='lecture-fixture', username='Duplicate',
                    learner_type='commercial', email=login.get().email)])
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
                                                enrolment_id=str(pk), status='completed')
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
