"""Verified recording aliases and exclusions preserve staff/access boundaries."""
import json
import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from ... import recording_identities as identities
from ...tutor_video_staff import teaching_addresses

TENANT = '11111111-1111-4111-8111-111111111111'
USER = '22222222-2222-4222-8222-222222222222'
ALIAS = {'staff_id': 7, 'staff_email': 'staff@example.invalid', 'email': 'tutor@example.invalid',
         'user_id': USER, 'tenant_id': TENANT}


class RecordingIdentityTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, RECORDING_IDENTITY_POLICY='{}', MICROSOFT_GRAPH_TENANT_ID=TENANT))

    def configured(self, **changes):
        value = {'version': 1, 'microsoft_identities': [dict(ALIAS)], **changes}
        self.enterContext(patch.dict(os.environ, RECORDING_IDENTITY_POLICY=json.dumps(value)))
        return value

    def test_unconfigured_owner_keeps_existing_mailbox_without_a_staff_lookup(self):
        with patch('learner_api.models.StaffUser.objects') as staff:
            self.assertEqual(identities.microsoft_user(' Coach@Example.invalid '), 'coach@example.invalid')
        staff.using.assert_not_called()

    def test_verified_alias_uses_object_id_and_does_not_modify_login_or_staff(self):
        self.configured()
        with patch('learner_api.models.StaffUser.objects') as staff:
            staff.using.return_value.filter.return_value.only.return_value.first.return_value = SimpleNamespace(email=ALIAS['staff_email'])
            self.assertEqual(identities.microsoft_user(ALIAS['staff_email']), USER)
            staff.using.return_value.filter.assert_called_once_with(pk=7)
            staff.update.assert_not_called()

    def test_changed_staff_owner_or_wrong_tenant_cannot_reuse_an_old_alias(self):
        self.configured()
        with patch('learner_api.models.StaffUser.objects') as staff:
            staff.using.return_value.filter.return_value.only.return_value.first.return_value = SimpleNamespace(email='another@example.invalid')
            with self.assertRaises(ValueError):
                identities.microsoft_user(ALIAS['staff_email'])
        with patch.dict(os.environ, MICROSOFT_GRAPH_TENANT_ID=str(uuid.uuid4())):
            with self.assertRaises(ValueError):
                identities.microsoft_user(ALIAS['staff_email'])

    def test_calendar_reads_use_the_verified_object_id_without_changing_the_logical_owner(self):
        from coach_api.recordings_calendar import load_coach_calendar
        self.configured()
        with patch('learner_api.models.StaffUser.objects') as staff, \
                patch('coach_api.views.get_graph_settings', return_value={'base_url':'https://graph.microsoft.com/v1.0'}), \
                patch('coach_api.views.microsoft_graph_request', return_value={'value':[]}) as graph:
            staff.using.return_value.filter.return_value.only.return_value.first.return_value = SimpleNamespace(email=ALIAS['staff_email'])
            self.assertEqual(load_coach_calendar(ALIAS['staff_email'],datetime(2026,11,26,tzinfo=timezone.utc),
                                                  datetime(2026,11,30,tzinfo=timezone.utc)),[])
        self.assertTrue(graph.call_args.args[1].startswith('users/'+USER+'/calendarView?'))
        self.assertNotIn(ALIAS['staff_email'],graph.call_args.args[1])

    def test_invalid_and_duplicate_identities_are_not_silently_ignored(self):
        for invalid in ({'excluded_staff_ids': ['7']}, {'excluded_staff_ids': [True]},
                        {'microsoft_identities': [ALIAS, ALIAS]},
                        {'microsoft_identities': [ALIAS, {**ALIAS,'staff_id':8,'staff_email':'other@example.invalid','email':'other-ms@example.invalid'}]},
                        {'microsoft_identities': [{**ALIAS, 'user_id': None}]},
                        {'microsoft_identities': [{**ALIAS, 'email': 'https://other.invalid'}]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                identities.validate_policy(invalid)

    def test_alias_and_test_exclusion_obey_current_grants_and_disabled_login(self):
        value = self.configured(excluded_staff_ids=[8])
        staff = [SimpleNamespace(id=7, email=ALIAS['staff_email'], access='tutor', access_extra='', status='FullUser'),
                 SimpleNamespace(id=8, email='test@example.invalid', access='coach', access_extra='', status='FullUser')]
        aliases = identities.teaching_aliases(staff, value)
        self.assertEqual(teaching_addresses(staff, aliases, excluded_staff_ids=[8]),
                         {ALIAS['staff_email'], ALIAS['email']})
        disabled = [{'subject_id': 7, 'email': ALIAS['staff_email'], 'is_active': False}]
        self.assertEqual(teaching_addresses(staff, aliases + disabled, excluded_staff_ids=[8]), set())
        staff[0].email = 'changed@example.invalid'
        self.assertEqual(identities.teaching_aliases(staff, value), [])

    def test_database_policy_requires_the_reserved_configuration_identity(self):
        with patch.dict(os.environ), override_settings(RECORDING_IDENTITY_POLICY=None):
            os.environ.pop('RECORDING_IDENTITY_POLICY', None)
            with patch('curriculum_api.models.CurriculumVideoImport.objects') as imports:
                imports.filter.return_value.first.return_value = SimpleNamespace(target_kind='coach_recording', status='ready', scope={})
                with self.assertRaises(ValueError):
                    identities.policy()
                imports.filter.return_value.first.return_value = SimpleNamespace(target_kind=identities.POLICY_KIND, status='reserved', scope={'excluded_staff_ids':[8]})
                self.assertEqual(identities.policy()['excluded_staff_ids'], [8])

    def test_selected_attendance_alias_obeys_staff_tenant_and_disabled_login_guards(self):
        value = self.configured(microsoft_identities=[{**ALIAS, 'attendance_emails': ['academic@example.invalid']}])
        person = SimpleNamespace(id=7, email=ALIAS['staff_email'], access='tutor', access_extra='', status='FullUser')
        aliases = identities.teaching_aliases([person], value)
        self.assertIn('academic@example.invalid', teaching_addresses([person], aliases))
        person.access = 'staff'
        self.assertEqual(teaching_addresses([person], aliases), set())
        person.access = 'tutor'
        disabled = [{'subject_id': 7, 'email': person.email, 'is_active': False}]
        self.assertEqual(teaching_addresses([person], aliases + disabled), set())
        self.assertEqual(teaching_addresses([person], aliases, excluded_staff_ids=[7]), set())
        with patch.dict(os.environ, MICROSOFT_GRAPH_TENANT_ID=str(uuid.uuid4())):
            self.assertEqual(identities.teaching_aliases([person], value), [])

    def test_attendance_alias_cannot_be_malformed_or_shared_across_staff(self):
        other = {**ALIAS, 'staff_id': 8, 'staff_email': 'other@example.invalid',
                 'email': 'other-ms@example.invalid', 'user_id': str(uuid.uuid4())}
        for extra in ('academic@example.invalid', [None], ['https://other.invalid'],
                      [ALIAS['email']], ['academic@example.invalid', ' Academic@Example.invalid '],
                      [other['email']]):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                identities.validate_policy({'microsoft_identities': [{**ALIAS, 'attendance_emails': extra}, other]})
