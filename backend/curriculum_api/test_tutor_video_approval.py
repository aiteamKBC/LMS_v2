"""Recording-specific guest consent cannot authorize another participant or file."""
from copy import deepcopy
from io import StringIO
from types import SimpleNamespace
import unittest
import json
import uuid
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .models import CurriculumVideoImport
from .tutor_video_evidence import APPROVAL_KIND, approved_guest_ids, confirmed_guest_ids, guest_approval_id
from .tutor_video_policy import VERSION, binding
from .tutor_video_jobs import POLICY_ID, POLICY_KIND
from .tutor_video_rebuild import queue_visual_upgrade
from .tutor_video_speaker import VISUAL_REVISION
from .bunny_stream import VideoImportError

VIDEO = '11111111-1111-4111-8111-111111111111'
PARTICIPANT = '22222222-2222-4222-8222-222222222222'
EMAIL = 'teacher@example.invalid'


def owner():
    value = SimpleNamespace(pk=uuid.UUID('33333333-3333-4333-8333-333333333333'),
        target_kind='live_session', target_id='SERIES', component_id='ART', status='ready',
        library_id='123', collection_id='COLLECTION', video_id=VIDEO,
        source_url='https://graph.microsoft.com/v1.0/original/content',
        source_at_start='https://graph.microsoft.com/v1.0/original/content',
        scope={'module_id':'MODULE', 'series_id':'SERIES', 'occurrence_id':'OCC', 'tutor_video_version':VERSION})
    value.scope['tutor_video_receipt'] = {'version':VERSION, 'binding':binding(value),
        'source_sha256':'a'*64, 'output_sha256':'b'*64, 'decode_verified':True,
        'video_id':VIDEO, 'library_id':'123', 'collection_id':'COLLECTION'}
    return value


def guest():
    return {'id':PARTICIPANT, 'name':'Example Guest Tutor', 'email':'', 'role':'presenter', 'service_account':False}


def approval(value):
    return {'version':1, 'binding':binding(value), 'source_sha256':'a'*64,
        'video_id':VIDEO, 'participant_id':PARTICIPANT, 'participant_name':'Example Guest Tutor',
        'role':'presenter', 'staff_id':7, 'staff_email':EMAIL, 'approved_at':'2026-12-02T12:00:00Z'}


class TutorGuestApprovalTests(unittest.TestCase):
    def setUp(self):
        self.asset, self.person = owner(), guest()
        self.approval = approval(self.asset)
        self.staff = SimpleNamespace(id=7, email=EMAIL)

    def check(self, people=None, addresses=None):
        return confirmed_guest_ids(self.asset, [self.person] if people is None else people,
                                   self.staff, {EMAIL} if addresses is None else addresses, self.approval)

    def test_owner_confirmation_authorizes_only_the_exact_guest(self):
        self.assertEqual(self.check(), {PARTICIPANT})

    def test_same_name_in_another_recording_has_no_consent(self):
        self.asset.pk = uuid.uuid4()
        self.assertEqual(self.check(), set())

    def test_changed_source_or_video_cannot_reuse_a_confirmation(self):
        original = deepcopy(self.asset)
        for field, value in [('source_sha256','c'*64), ('video_id','different')]:
            self.asset = deepcopy(original)
            self.approval = {**approval(original), field:value}
            self.assertEqual(self.check(), set())

    def test_disabled_or_changed_staff_identity_removes_the_grant(self):
        self.assertEqual(self.check(addresses=set()), set())
        self.staff.email = 'other@example.invalid'
        self.assertEqual(self.check(), set())

    def test_an_attendee_cannot_be_confirmed_as_a_teaching_presenter(self):
        self.person['role'] = self.approval['role'] = 'attendee'
        self.assertEqual(self.check(), set())

    def test_signed_email_conflicts_and_ambiguous_names_cannot_be_overridden(self):
        self.person['email'] = 'learner@example.invalid'
        self.assertEqual(self.check(), set())
        self.person['email'] = ''
        self.assertEqual(self.check([self.person, {**self.person, 'id':'different'}]), set())

    def test_changed_id_role_or_conflicting_identity_stays_hidden(self):
        for field, value in [('id','different'), ('role','attendee'), ('service_account',True)]:
            with self.subTest(field=field):
                self.person = {**guest(), field:value}
                self.assertEqual(self.check(), set())

    def test_only_verified_replacement_lineage_can_inherit_confirmation(self):
        child = owner()
        child.pk, child.status = uuid.uuid4(), 'queued'
        child.scope = {'previous_live_import_id':str(self.asset.pk)}
        journal = SimpleNamespace(target_kind=APPROVAL_KIND, status='reserved', target_id=str(self.asset.pk),
                                  component_id=self.asset.component_id, scope=self.approval)
        with patch('curriculum_api.live_recording_migration.checked_previous', return_value=self.asset) as previous, \
                patch('curriculum_api.models.CurriculumVideoImport.objects') as journals, \
                patch('learner_api.models.StaffUser.objects') as staff:
            journals.filter.return_value.first.return_value = journal
            staff.using.return_value.filter.return_value.only.return_value.first.return_value = self.staff
            self.assertEqual(approved_guest_ids(child, [self.person], {EMAIL}), {PARTICIPANT})
            previous.assert_called_once_with(child)
        with patch('curriculum_api.live_recording_migration.checked_previous', return_value=child):
            self.assertEqual(approved_guest_ids(child, [self.person], {EMAIL}), set())


class TutorGuestApprovalCommandTests(TestCase):
    def setUp(self):
        value = owner()
        fields = {key:item for key,item in vars(value).items() if key != 'pk'}
        self.asset = CurriculumVideoImport.objects.create(id=value.pk, fingerprint='confirmed-guest-source',
                                                          title='Synthetic lesson', **fields)
        self.person = guest()
        self.staff = self.enterContext(patch('learner_api.models.StaffUser.objects'))
        self.staff.using.return_value.filter.return_value.only.return_value.first.return_value = SimpleNamespace(id=7, email=EMAIL)
        self.enterContext(patch('curriculum_api.tutor_video_evidence.current_recording', return_value={}))
        self.evidence = self.enterContext(patch('curriculum_api.tutor_video_evidence.evidence', return_value={'people':[self.person]}))
        self.addresses = self.enterContext(patch('curriculum_api.tutor_video_staff.trusted_teaching_addresses', return_value=({EMAIL}, '')))

    def approve(self, **changes):
        options = {'import_id':str(self.asset.pk), 'expected_video_id':VIDEO, 'source_sha256':'a'*64,
                   'staff_id':7, 'participant_id':PARTICIPANT, 'participant_name':'Example Guest Tutor', **changes}
        output = StringIO()
        call_command('approve_tutor_recording_guest', stdout=output, **options)
        return output.getvalue()

    def test_confirmation_creates_only_its_audit_journal_and_keeps_ready_playback(self):
        original_scope = deepcopy(self.asset.scope)
        self.assertIn('"approved": true', self.approve())
        self.asset.refresh_from_db()
        journal = CurriculumVideoImport.objects.get(pk=guest_approval_id(self.asset))
        self.assertEqual(journal.scope['participant_id'], PARTICIPANT)
        self.assertEqual(approved_guest_ids(self.asset, [self.person], {EMAIL}), {PARTICIPANT})
        self.assertEqual(self.asset.scope, original_scope)
        self.assertEqual((self.asset.status, self.asset.video_id), ('ready', VIDEO))
        self.assertEqual(CurriculumVideoImport.objects.count(), 2)
        self.staff.update.assert_not_called()

    def test_missing_active_grant_rolls_back_without_an_approval(self):
        self.addresses.return_value = (set(), '')
        with self.assertRaises(CommandError): self.approve()
        self.asset.refresh_from_db()
        self.assertFalse(CurriculumVideoImport.objects.filter(target_kind=APPROVAL_KIND).exists())

    def test_stale_source_and_a_signed_student_address_are_not_confirmable(self):
        with self.assertRaises(CommandError): self.approve(source_sha256='c'*64)
        self.person['email'] = 'learner@example.invalid'
        with self.assertRaises(CommandError): self.approve()
        self.asset.refresh_from_db()
        self.assertFalse(CurriculumVideoImport.objects.filter(target_kind=APPROVAL_KIND).exists())

    def test_exact_replay_retains_the_original_consent_timestamp_without_writing(self):
        self.approve()
        journal = CurriculumVideoImport.objects.get(pk=guest_approval_id(self.asset))
        original_scope, original_update = deepcopy(journal.scope), journal.updated_at
        self.asset.scope['live_replacement_import_id'] = str(uuid.uuid4())
        self.asset.save(update_fields=['scope'])
        self.assertTrue(json.loads(self.approve())['unchanged'])
        journal.refresh_from_db()
        self.assertEqual(journal.scope, original_scope)
        self.assertEqual(journal.updated_at, original_update)
        self.assertEqual(CurriculumVideoImport.objects.count(), 2)

    def test_a_different_participant_cannot_replace_the_first_confirmation(self):
        self.approve()
        self.person['id'] = '44444444-4444-4444-8444-444444444444'
        with self.assertRaises(CommandError): self.approve(participant_id=self.person['id'])
        journal = CurriculumVideoImport.objects.get(pk=guest_approval_id(self.asset))
        self.assertEqual(journal.scope['participant_id'], PARTICIPANT)
        self.assertEqual(CurriculumVideoImport.objects.count(), 2)

    def test_a_different_staff_identity_cannot_replace_the_first_confirmation(self):
        self.approve()
        self.staff.using.return_value.filter.return_value.only.return_value.first.return_value = SimpleNamespace(id=8, email='other@example.invalid')
        self.addresses.return_value = ({'other@example.invalid'}, '')
        with self.assertRaises(CommandError): self.approve(staff_id=8)
        journal = CurriculumVideoImport.objects.get(pk=guest_approval_id(self.asset))
        self.assertEqual((journal.scope['staff_id'], journal.scope['staff_email']), (7, EMAIL))
        self.assertEqual(CurriculumVideoImport.objects.count(), 2)

    def prepare_current_render(self):
        self.task = 'arn:aws:ecs:eu-west-2:123456789012:task-definition/tutor-video:9'
        CurriculumVideoImport.objects.create(pk=POLICY_ID, target_kind=POLICY_KIND, status='reserved',
            fingerprint='consent-rebuild-policy', scope={'enabled':True, 'task_definition':self.task})
        self.asset.scope['tutor_video_receipt']['visual_revision'] = VISUAL_REVISION
        self.asset.save(update_fields=['scope'])
        def evidence(asset, recording):
            confirmed = approved_guest_ids(asset, [self.person], self.addresses.return_value[0])
            return {'people':[{**self.person, 'trusted_staff':self.person['id'] in confirmed}]}
        self.evidence.side_effect = evidence

    def queue_current(self):
        return queue_visual_upgrade(self.asset, expected_video_id=VIDEO,
            source_sha256='a'*64, task_definition=self.task)

    def test_new_consent_can_rebuild_current_revision_once_without_a_repeat_on_its_child(self):
        self.prepare_current_render()
        with self.assertRaises(VideoImportError): self.queue_current()
        self.approve()
        child = self.queue_current()
        self.assertEqual(self.queue_current().pk, child.pk)
        self.asset.refresh_from_db()
        self.assertEqual((self.asset.status, self.asset.video_id), ('ready', VIDEO))
        child.status, child.video_id = 'ready', '55555555-5555-4555-8555-555555555555'
        child.scope.update(tutor_video_version=VERSION, tutor_video_receipt={
            **self.asset.scope['tutor_video_receipt'], 'binding':binding(child), 'video_id':child.video_id})
        child.save()
        self.assertEqual(approved_guest_ids(child, [self.person], {EMAIL}), {PARTICIPANT})
        with self.assertRaises(VideoImportError):
            queue_visual_upgrade(child, expected_video_id=child.video_id,
                source_sha256='a'*64, task_definition=self.task)
        self.assertEqual(CurriculumVideoImport.objects.count(), 4)

    def test_revoked_guest_grant_cannot_spend_a_current_revision_rebuild(self):
        self.prepare_current_render()
        self.approve()
        self.addresses.return_value = (set(), '')
        with self.assertRaises(VideoImportError): self.queue_current()
        self.asset.refresh_from_db()
        self.assertEqual((self.asset.status, self.asset.video_id), ('ready', VIDEO))
        self.assertEqual(CurriculumVideoImport.objects.count(), 3)

    def test_fresh_consent_must_target_the_current_head(self):
        self.asset.scope['live_replacement_import_id'] = str(uuid.uuid4())
        self.asset.save(update_fields=['scope'])
        with self.assertRaises(CommandError): self.approve()
        self.assertFalse(CurriculumVideoImport.objects.filter(target_kind=APPROVAL_KIND).exists())
