"""Configuration writes are scoped, verified, and never alter people or meetings."""
from copy import deepcopy
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from ...models import CurriculumVideoImport
from ...recording_identities import POLICY_ID, POLICY_KIND

TENANT = '11111111-1111-4111-8111-111111111111'
USER = '22222222-2222-4222-8222-222222222222'


class RecordingIdentityCommandTests(TestCase):
    def setUp(self):
        self.staff = self.enterContext(patch('learner_api.models.StaffUser.objects'))
        self.query = self.staff.using.return_value
        self.query.filter.return_value.values_list.return_value = [11]
        self.query.filter.return_value.first.return_value = SimpleNamespace(
            id=7, email='login@example.invalid', access='tutor', access_extra='', status='FullUser')
        self.query.filter.return_value.exclude.return_value.exists.return_value = False
        self.accounts = self.enterContext(patch('login.models.LoginAccount.objects'))
        self.accounts.using.return_value.filter.return_value.exists.return_value = False
        self.accounts.using.return_value.filter.return_value.exclude.return_value.exists.return_value = False
        self.enterContext(patch('coach_api.views.get_graph_settings', return_value={'tenant_id':TENANT}))
        self.graph = self.enterContext(patch('coach_api.views.microsoft_graph_request'))
        self.user = {'id':USER,'mail':'teams@example.invalid','userPrincipalName':'teams@example.invalid',
                     'accountEnabled':True,'userType':'Member'}
        self.graph.side_effect = [self.user, {'id':'verified-calendar'}]

    def test_exclusion_is_reversible_and_preserves_unrelated_configuration(self):
        call_command('configure_recording_identity', exclude_staff_id=[11], stdout=StringIO())
        row = CurriculumVideoImport.objects.get(pk=POLICY_ID)
        self.assertEqual(row.target_kind,POLICY_KIND)
        self.assertEqual(row.status,'reserved')
        self.assertEqual(row.scope['excluded_staff_ids'],[11])
        self.graph.assert_not_called()
        row.scope['operator_note']='retained';row.save(update_fields=['scope'])
        call_command('configure_recording_identity', include_staff_id=[11], stdout=StringIO())
        row.refresh_from_db()
        self.assertEqual(row.scope['excluded_staff_ids'],[])
        self.assertEqual(row.scope['operator_note'],'retained')

    def bind(self, **options):
        self.query.filter.return_value.values_list.return_value = []
        call_command('configure_recording_identity', staff_id=7, microsoft_user_id=USER,
                     verified_email='teams@example.invalid', stdout=StringIO(), **options)

    def test_verified_binding_only_writes_the_configuration_journal(self):
        self.bind()
        row=CurriculumVideoImport.objects.get(pk=POLICY_ID)
        identity=row.scope['microsoft_identities'][0]
        self.assertEqual(identity['staff_id'],7)
        self.assertEqual(identity['staff_email'],'login@example.invalid')
        self.assertEqual(identity['user_id'],USER)
        self.assertEqual(identity['email'],'teams@example.invalid')
        self.assertEqual(CurriculumVideoImport.objects.count(),1)
        self.assertTrue(all(call.args[0]=='GET' for call in self.graph.call_args_list))
        self.staff.update.assert_not_called();self.accounts.update.assert_not_called()

    def test_unverified_email_disabled_guest_or_missing_calendar_cannot_be_bound(self):
        for changes in ({'mail':'other@example.invalid','userPrincipalName':'other@example.invalid'},
                        {'accountEnabled':False},{'userType':'Guest'}):
            self.graph.side_effect=[{**self.user,**changes}]
            with self.subTest(changes=changes), self.assertRaises(CommandError):
                self.bind()
            self.assertFalse(CurriculumVideoImport.objects.exists())
        self.graph.side_effect=[self.user, PermissionError('Mailbox unavailable')]
        with self.assertRaises(PermissionError):self.bind()
        self.assertFalse(CurriculumVideoImport.objects.exists())

    def test_microsoft_email_owned_by_another_login_cannot_be_rebound(self):
        self.accounts.using.return_value.filter.return_value.exclude.return_value.exists.return_value = True
        with self.assertRaisesRegex(CommandError,'another LMS login'):
            self.bind()
        self.assertFalse(CurriculumVideoImport.objects.exists())
        self.graph.assert_called_once()

    def test_other_mails_are_not_automatically_enabled_as_teaching_addresses(self):
        self.user['otherMails'] = ['academic@example.invalid']
        self.bind()
        self.assertNotIn('attendance_emails', CurriculumVideoImport.objects.get(pk=POLICY_ID).scope['microsoft_identities'][0])

    def test_explicit_directory_attendance_alias_is_saved_without_changing_mailbox(self):
        CurriculumVideoImport.objects.create(pk=POLICY_ID, target_kind=POLICY_KIND, status='reserved',
            fingerprint='pending', scope={'pending_microsoft_identities': [{'staff_id':7}, {'staff_id':8}]})
        self.user['otherMails'] = ['academic@example.invalid']
        self.bind(attendance_email=[' Academic@Example.invalid '])
        value = CurriculumVideoImport.objects.get(pk=POLICY_ID).scope
        identity = value['microsoft_identities'][0]
        self.assertEqual(identity['email'], 'teams@example.invalid')
        self.assertEqual(identity['attendance_emails'], ['academic@example.invalid'])
        self.assertEqual(value['pending_microsoft_identities'], [{'staff_id':8}])
        self.assertTrue(all(call.args[0] == 'GET' for call in self.graph.call_args_list))
        self.staff.update.assert_not_called(); self.accounts.update.assert_not_called()

    def test_unlisted_attendance_address_cannot_be_enabled(self):
        self.user['otherMails'] = ['different@example.invalid']
        with self.assertRaisesRegex(CommandError, 'attendance address'):
            self.bind(attendance_email=['academic@example.invalid'])
        self.assertFalse(CurriculumVideoImport.objects.exists())
        self.graph.assert_called_once()

    def test_attendance_alias_owned_by_another_login_is_rejected(self):
        self.user['otherMails'] = ['academic@example.invalid']
        self.accounts.using.return_value.filter.return_value.exclude.return_value.exists.side_effect = [False, True]
        with self.assertRaisesRegex(CommandError, 'another LMS login'):
            self.bind(attendance_email=['academic@example.invalid'])
        self.assertFalse(CurriculumVideoImport.objects.exists())
