"""Synthetic attendance and transcripts. Database cases use the isolated attendee runner."""
from dataclasses import replace
from datetime import timedelta
import importlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.db import connection, transaction
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from learner_api.models import EnrolmentUser
from . import lecture_attribution as lecturers, lecture_reviews as reviews, lecture_visitors as visitors
from .feedback_delivery import Attendee, LectureOccurrence, QR_SCHEDULE_SOURCE, sync_post_lecture_feedback
from .models import FeedbackDelivery, FeedbackDeliveryRecipient, FeedbackForm, FeedbackQuestion, FeedbackSection


def evidence():
    start, end = '2026-01-01T12:00:00Z', '2026-01-01T12:20:00Z'
    staff = {'one@example.test': {11: 'Teacher One'}, 'two@example.test': {12: 'Teacher Two'}}
    attendees = [
        dict(identity={'id': address, 'displayName': next(iter(teachers.values()))},
             emailAddress=address, role='Presenter', attendanceIntervals=[dict(joinDateTime=start, leaveDateTime=end)])
        for address, teachers in staff.items()
    ]
    common = dict(occurrence_id='lecture', content_correlation_id='part', created_datetime=start, end_datetime=end)
    timeline = dict(version=1, cues=[dict(speaker='Teacher Two', start=t, end=t + 59) for t in range(0, 1200, 60)])
    parts = [dict(id=1, artifact_type='recording', metadata={}, **common),
             dict(id=2, artifact_type='transcript', metadata=dict(lmsTranscriptTimeline=timeline), **common)]
    return attendees, parts, staff


class LecturerTests(unittest.TestCase):
    def test_shared_teaching_directory_does_not_override_disabled_or_different_primary_owners(self):
        address = 'two@example.test'
        staff = [SimpleNamespace(id=pk, pk=pk, email=address, username='Teacher Two',
                                 access='tutor', access_extra='', status='Active') for pk in [12, 13]]
        accounts = [dict(subject_id=12, email=address, is_active=True)]
        with patch.object(lecturers.StaffUser.objects, 'using') as people, \
                patch.object(lecturers.LoginAccount.objects, 'using') as logins, \
                patch.object(lecturers, 'policy', return_value={}):
            people.return_value.only.return_value = staff
            logins.return_value.filter.return_value.values.return_value = accounts
            self.assertEqual(lecturers.teaching_directory()[address], {12: 'Teacher Two', 13: 'Teacher Two'})
            accounts.append(dict(subject_id=13, email=address, is_active=False))
            self.assertNotIn(address, lecturers.teaching_directory())
            accounts[1]['is_active'] = True
            staff[1].email = 'another@example.test'
            self.assertNotIn(address, lecturers.teaching_directory())

    def test_shared_mailbox_requires_unanimous_label_and_signed_in_speaker(self):
        records, parts, directory = evidence()
        owners = directory['two@example.test']
        owners[13] = 'Teacher Two'
        self.assertEqual(lecturers.decide(records, parts, directory).reason, 'staff_identity_ambiguous')
        records[1]['identity'].update(id=str(uuid4()), tenantId=str(uuid4()))
        expected = lecturers.Decision('verified', 'shared_teaching_label', 'Teacher Two')
        self.assertEqual(lecturers.decide(records, parts, directory), expected)
        owners[13] = 'Other Teacher'
        self.assertEqual(lecturers.decide(records, parts, directory).reason, 'staff_identity_ambiguous')
        owners[12] = 'Other Teacher'
        self.assertEqual(lecturers.decide(records, parts, directory).state, 'review')

    def test_visiting_speaker_must_be_signed_in_and_unambiguous_on_the_final_report(self):
        records, _, _ = evidence()
        person = records[1]
        person.update(attendanceReportId='report', rowId='row')
        person['identity'].update(tenantId=str(uuid4()), id=str(uuid4()))
        delivery = SimpleNamespace(group_id='group', attendance_reference='report')

        def visitor():
            speaker = lecturers.roster(records, timezone.now(), {})[1]
            return visitors._visitor(delivery, speaker, records, {})

        with patch.object(visitors, '_external', return_value=True):
            self.assertEqual(visitor().name, 'Teacher Two')
            for values in [{'tenantId': ''}, {'id': str(uuid4())[:8]}, {'tenantId': '0' * 32},
                           {'@odata.type': '#microsoft.graph.applicationIdentity'},
                           {'@odata.type': '#microsoft.graph.guestIdentity'},
                           {'displayName': 'Note Taker'}, {'displayName': 'Name\nhttps://example.test'}]:
                with self.subTest(values=values), patch.dict(person['identity'], values):
                    self.assertIsNone(visitor())
            for values in [{'attendanceReportId': 'other'}, {'identityAmbiguous': True},
                           {'emailAddress': 'invalid'}, {'emailAddress': ''}]:
                with self.subTest(values=values), patch.dict(person, values):
                    self.assertIsNone(visitor())
            with patch.dict(records[0]['identity'], {'displayName': 'Teacher Two'}):
                self.assertIsNone(visitor())
            with patch.dict(records[0], {'emailAddress': person['emailAddress']}):
                self.assertIsNone(visitor())

    def test_visiting_speaker_requires_sustained_dominance_across_all_recordings(self):
        records, parts, _ = evidence()
        cues = parts[1]['metadata']['lmsTranscriptTimeline']['cues']
        choices = {r['identity']['id']: visitors.Visitor(str(i), str(i), r['identity']['displayName'])
                   for i, r in enumerate(records)}
        with patch.object(visitors, 'candidates', return_value=choices):
            def assess():
                return lecturers.visiting_speakers(None, records, parts, {})

            for cue in cues[:4]:
                cue['speaker'] = 'Other Voice'
            self.assertEqual(assess()[1].name, 'Teacher Two')
            with patch.dict(records[1], {'attendanceIntervals': []}):
                self.assertIsNone(assess()[1])
            with patch.dict(parts[1], {'metadata': {}}):
                self.assertIsNone(assess()[1])
            extra = [dict(part, id=part['id'] + 2, content_correlation_id='second') for part in parts]
            extra[1]['metadata'] = {'lmsTranscriptTimeline': dict(
                version=1, cues=[dict(cue, speaker='Teacher One') for cue in cues])}
            self.assertIsNone(lecturers.visiting_speakers(None, records, parts + extra, {})[1])
            with patch.dict(extra[1], {'metadata': {}}):
                self.assertIsNone(lecturers.visiting_speakers(None, records, parts + extra, {})[1])
            for cue in cues[:12]:
                cue['speaker'] = 'Other Voice'
            self.assertIsNone(assess()[1])
            for cue in cues[:12]:
                cue['speaker'] = 'Teacher One'
            speakers, winner = assess()
            self.assertEqual(len(speakers), 2)
            self.assertIsNone(winner)

    def test_reviewed_alias_is_bound_to_active_staff_tenant_subject_email_and_label(self):
        register, parts, staff = evidence()
        identity = register[1]['identity']
        identity.update(id=str(uuid4()), tenantId=str(uuid4()))
        staff['two@example.test'][12] = 'Directory Name'
        person = lecturers.roster(register, timezone.now(), staff)[1]
        digest = lecturers.speaker_digest(person)
        self.assertTrue(digest)
        aliases = {(12, digest): 'Teacher Two'}
        self.assertEqual(lecturers.decide(register, parts, staff, aliases=aliases).name, 'Teacher Two')
        self.assertEqual(lecturers.decide(register, parts, staff).state, 'review')
        for key in ['tenantId', 'id']:
            with patch.dict(identity, {key: str(uuid4())}):
                self.assertEqual(lecturers.decide(register, parts, staff, aliases=aliases).state, 'review')
        for substitute in [{}, {17: 'Directory Name'}, {12: 'Directory Name', 17: 'Other'}]:
            with patch.dict(staff, {'two@example.test': substitute}):
                self.assertEqual(lecturers.decide(register, parts, staff, aliases=aliases).state, 'review')
        with patch.dict(register[1], {'emailAddress': 'alternate@example.test'}), \
                patch.dict(staff, {'alternate@example.test': {12: 'Directory Name'}}):
            self.assertEqual(lecturers.decide(register, parts, staff, aliases=aliases).state, 'review')
        with patch.dict(aliases, {(12, digest): 'Other'}):
            self.assertEqual(lecturers.decide(register, parts, staff, aliases=aliases).state, 'review')
        self.assertEqual(lecturers.decide(register, [], staff, aliases=aliases).state, 'pending')

    def test_substitute_speaker_needs_both_identity_and_sustained_teaching(self):
        register, parts, staff = evidence()
        self.assertEqual(lecturers.decide(register, parts, staff).name, 'Teacher Two')
        self.assertEqual(lecturers.decide(register, parts, {}).state, 'review')
        staff['two@example.test'][12] = 'Another Person'
        self.assertEqual(lecturers.decide(register, parts, staff).reason, 'staff_name_mismatch')
        staff['two@example.test'][13] = 'Teacher Two'
        self.assertEqual(lecturers.decide(register, parts, staff).state, 'review')

    def test_late_evidence_is_retryable_and_handover_is_reviewed(self):
        register, parts, staff = evidence()
        self.assertEqual(lecturers.decide([], parts, staff).state, 'pending')
        self.assertEqual(lecturers.decide(register, [], staff).state, 'pending')
        self.assertEqual(lecturers.decide(register, parts[:1], staff).state, 'pending')
        for cue in parts[1]['metadata']['lmsTranscriptTimeline']['cues'][:10]:
            cue['speaker'] = 'Teacher One'
        self.assertEqual(lecturers.decide(register, parts, staff).reason, 'multiple_teachers')

    def test_learner_employer_and_unrelated_staff_cannot_read_or_confirm(self):
        for role in ['learner', 'employer', 'staff']:
            with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role=role)), \
                    patch('login.permissions._accesses_of', return_value=set()):
                self.assertEqual(reviews.review(RequestFactory().get('/')).status_code, 403)
                request = RequestFactory().post('/', data={}, content_type='application/json')
                request._dont_enforce_csrf_checks = True
                self.assertEqual(reviews.review(request).status_code, 403)
        self.assertEqual(reviews.review(RequestFactory().post('/')).status_code, 403)


@unittest.skipUnless(getattr(settings, 'ATTENDEE_TEST_ISOLATED', False), 'Disposable PostgreSQL required')
class LecturerPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert connection.vendor == 'postgresql' and connection.settings_dict['NAME'].startswith('lms_attendee_')
        for name in ['0022_lecture_attribution', '0024_lecture_speaker_aliases']:
            migration = importlib.import_module('engagement_api.migrations.' + name)
            for _ in range(2):
                with connection.schema_editor() as editor:
                    migration.install(None, editor)

    def setUp(self):
        module = str(uuid4())
        self.form = FeedbackForm.objects.create(title='Teaching', form_type='post_lecture', status='published',
                                                delivery_scope='module', module_catalogue_id=module, created_by='test')
        section = FeedbackSection.objects.create(form=self.form, title='Session')
        FeedbackQuestion.objects.create(section=section, question_type='long_text', question_text='How was the session?')
        self.lecture = LectureOccurrence(key=str(uuid4()), module_catalogue_id=module,
                                         tutor_name='Teacher One', starts_at=timezone.now(),
                                         attendance_source=lecturers.ATTENDANCE)
        self.register, self.parts, self.staff = evidence()

    def sync(self):
        result = sync_post_lecture_feedback(self.lecture, [], attendance_finalized=True)
        return FeedbackDelivery.objects.get(pk=result['deliveryIds'][0])

    def test_automatic_verification_once_per_final_register(self):
        delivery = self.sync()
        self.assertEqual(delivery.tutor_name, '')
        with patch.object(lecturers, 'evidence', return_value=(self.register, self.parts)), \
                patch.object(lecturers, 'teaching_directory', return_value=self.staff):
            self.assertEqual(lecturers.process_pending(), {'verified': 1})
            self.assertEqual(self.sync().tutor_name, 'Teacher Two')
            self.assertEqual(lecturers.process_pending(), {})

    def test_final_register_signals_mail_for_new_or_restored_work_with_general_mail_off(self):
        learner_id = 99582
        attendees = [Attendee(learner_id=str(learner_id))]
        with transaction.atomic(), patch('engagement_api.feedback_delivery.activation_time', return_value=None), \
                patch('coach_api.graph_wakeup.notify') as notify:
            EnrolmentUser._base_manager.bulk_create([
                EnrolmentUser(id=learner_id, username='Test attendee', learner_type='apprenticeship'),
            ])
            delivery = self.sync()
            notify.assert_called_once_with('mail')
            notify.reset_mock()
            sync_post_lecture_feedback(self.lecture, attendees, attendance_finalized=True)
            notify.assert_called_once_with('mail')
            notify.reset_mock()
            sync_post_lecture_feedback(self.lecture, attendees, attendance_finalized=True)
            notify.assert_not_called()
            delivery.recipients.update(revoked_at=timezone.now())
            sync_post_lecture_feedback(self.lecture, attendees, attendance_finalized=True)
            notify.assert_called_once_with('mail')
            transaction.set_rollback(True)

    def test_repeated_register_reads_recipients_once_without_rewriting_unchanged_rows(self):
        learners = list(range(99600, 99625))
        attendees = [Attendee(learner_id=str(learner)) for learner in learners]
        with transaction.atomic(), patch('engagement_api.feedback_delivery.activation_time', return_value=None):
            EnrolmentUser._base_manager.bulk_create([
                EnrolmentUser(id=learner, username='Test attendee', learner_type='apprenticeship') for learner in learners
            ])
            sync_post_lecture_feedback(self.lecture, attendees, attendance_finalized=True)
            with CaptureQueriesContext(connection) as queries:
                result = sync_post_lecture_feedback(self.lecture, attendees, attendance_finalized=True)
            self.assertEqual(result['recipientsMatched'], len(learners))
            recipient_queries = [entry['sql'] for entry in queries if 'feedback_delivery_recipients' in entry['sql']]
            self.assertEqual(len(recipient_queries), 1)
            self.assertTrue(recipient_queries[0].lstrip().startswith('SELECT'))
            transaction.set_rollback(True)

    def test_approved_alias_applies_to_its_group_only_while_source_is_valid(self):
        self.lecture = replace(self.lecture, group_id=str(uuid4()))
        first = self.sync()
        self.register[1]['identity'].update(id=str(uuid4()), tenantId=str(uuid4()))
        with patch.object(lecturers, 'evidence', return_value=(self.register, self.parts)):
            self.assertEqual(lecturers.resolve(first.pk, self.staff), 'verified')
            self.staff['two@example.test'][12] = 'Directory Name'
            person = lecturers.roster(self.register, timezone.now(), self.staff)[1]
            digest = lecturers.speaker_digest(person)
            with connection.cursor() as cursor:
                cursor.execute("""INSERT INTO "Feedback".lecture_speaker_aliases
                    (group_id,staff_id,identity_digest,display_name,source_delivery_id)
                    VALUES (%s,12,%s,'Teacher Two',%s)""", [self.lecture.group_id, digest, first.pk])
            self.assertEqual(lecturers.approved_speakers('other'), {})
            self.lecture = replace(self.lecture, key=str(uuid4()))
            second = self.sync()
            self.assertEqual(lecturers.resolve(second.pk, self.staff), 'verified')
            second.refresh_from_db()
            self.assertEqual(second.tutor_name, 'Teacher Two')
            FeedbackDelivery.objects.filter(pk=first.pk).update(status='cancelled')
            self.assertFalse(lecturers.approved_speakers(self.lecture.group_id))

    def test_cancelled_lecture_stays_cancelled_on_reconciliation(self):
        delivery = self.sync()
        revoked = timezone.now()
        recipient = FeedbackDeliveryRecipient.objects.create(
            delivery=delivery, learner_id='9999', learner_name='Synthetic', revoked_at=revoked)
        FeedbackDelivery.objects.filter(pk=delivery.pk).update(status='cancelled')
        result = sync_post_lecture_feedback(self.lecture, [], attendance_finalized=True)
        self.assertEqual(result['deliveryIds'], [])
        self.assertEqual(lecturers.resolve(delivery.pk, self.staff), 'skipped')
        self.assertEqual(lecturers.process_pending(), {})
        delivery.refresh_from_db()
        recipient.refresh_from_db()
        self.assertEqual(delivery.status, 'cancelled')
        self.assertEqual(recipient.revoked_at, revoked)
        self.assertFalse(json.loads(reviews._queue().content)['lectures'])

    def test_qr_conversion_missing_media_review_authorisation_and_stale_decision(self):
        FeedbackDelivery.objects.create(form=self.form, occurrence_key=self.lecture.key, tutor_name='Teacher One',
                                        module_catalogue_id=self.lecture.module_catalogue_id, available_at=timezone.now(),
                                        attendance_source=QR_SCHEDULE_SOURCE)
        delivery = self.sync()
        self.assertEqual(delivery.tutor_name, '')
        with patch.object(lecturers, 'evidence', return_value=(self.register, [])):
            self.assertEqual(lecturers.resolve(delivery.pk, self.staff), 'pending')
            self.assertEqual(lecturers.resolve(delivery.pk, self.staff), 'skipped')
            with connection.cursor() as cursor:
                cursor.execute(f'UPDATE {lecturers.TABLE} SET created_at=%s,next_check_at=now() WHERE delivery_id=%s',
                               [timezone.now() - timedelta(days=2), delivery.pk])
            self.assertEqual(lecturers.resolve(delivery.pk, self.staff), 'review')
        actor = SimpleNamespace(role='staff', pk=7)
        with patch.object(reviews, 'teaching_directory', return_value=self.staff), \
                patch.object(reviews, 'authenticate_request', return_value=actor), \
                patch('login.permissions.authenticate_request', return_value=actor), \
                patch('login.permissions._accesses_of', return_value={reviews.ACCESS_CURRICULUM}):
            result = json.loads(reviews.review(RequestFactory().get('/')).content)
            row = next(r for r in result['lectures'] if r['id'] == delivery.pk)
            self.assertEqual(row['scheduled'], 'Teacher One')

            def save(pk):
                payload = dict(deliveryId=delivery.pk, staffId=pk, revision=row['revision'])
                request = RequestFactory().post('/', data=payload, content_type='application/json')
                request._dont_enforce_csrf_checks = True
                return reviews.review(request).status_code

            self.assertEqual(save(999), 400)
            self.assertEqual(save(12), 200)
            self.assertEqual(save(11), 409)
            self.assertEqual(self.sync().tutor_name, 'Teacher Two')
            self.assertEqual(lecturers.resolve(delivery.pk, self.staff), 'skipped')
            self.assertFalse(json.loads(reviews.review(RequestFactory().get('/')).content)['lectures'])
