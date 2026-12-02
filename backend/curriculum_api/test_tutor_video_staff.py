"""Synthetic staff grants; no login mutations or directory lookups."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from django.db import DatabaseError

from .tutor_video_staff import teaching_addresses, trusted_teaching_addresses


def person(identifier, email, access='tutor', extra='', status='FullUser'):
    return SimpleNamespace(id=identifier, email=email, access=access, access_extra=extra, status=status)


class TutorStaffTests(unittest.TestCase):
    def test_tutor_and_cover_coach_use_explicit_global_grants(self):
        staff = [person(1, 'Tutor@Example.invalid'), person(2, 'cover@example.invalid', 'coach'),
                 person(3, 'extra@example.invalid', 'staff', ' Tutor, Coach '),
                 person(4, 'admin@example.invalid', 'super-admin')]
        self.assertEqual(teaching_addresses(staff, []),
                         {'tutor@example.invalid', 'cover@example.invalid', 'extra@example.invalid'})

    def test_disabled_archived_and_unset_grants_cannot_seed_a_camera(self):
        staff = [person(1, 'disabled@example.invalid'), person(2, 'archived@example.invalid', status='archived'),
                 person(3, 'ungranted@example.invalid', access='')]
        accounts = [{'subject_id': 1, 'email': 'disabled@example.invalid', 'is_active': False}]
        self.assertEqual(teaching_addresses(staff, accounts), set())

    def test_login_alias_is_allowed_only_for_same_unambiguous_staff_owner(self):
        staff = [person(1, 'one@example.invalid'), person(2, 'two@example.invalid')]
        accounts = [{'subject_id': 1, 'email': 'alias@example.invalid', 'is_active': True},
                    {'subject_id': 2, 'email': 'one@example.invalid', 'is_active': True}]
        self.assertEqual(teaching_addresses(staff, accounts), {'two@example.invalid', 'alias@example.invalid'})

    def test_duplicate_email_with_non_teacher_is_not_trusted(self):
        self.assertEqual(teaching_addresses([person(1, 'same@example.invalid'),
            person(2, 'SAME@example.invalid', access='staff')], []), set())

    def test_same_mailbox_tutor_and_coach_rows_keep_the_teaching_identity(self):
        staff = [person(1, 'teacher@example.invalid', access='coach'),
                 person(2, 'Teacher@Example.invalid', access='tutor')]
        accounts = [{'subject_id': 1, 'email': 'teacher@example.invalid', 'is_active': True}]
        self.assertEqual(teaching_addresses(staff, accounts), {'teacher@example.invalid'})

    def test_duplicate_teacher_rows_do_not_override_disabled_or_excluded_owner(self):
        staff = [person(1, 'same@example.invalid'), person(2, 'same@example.invalid', access='coach')]
        self.assertEqual(teaching_addresses(staff, [
            {'subject_id': 2, 'email': 'same@example.invalid', 'is_active': False}]), set())
        self.assertEqual(teaching_addresses(staff, [], excluded_staff_ids={2}), set())
        staff[1].status = 'archived'
        self.assertEqual(teaching_addresses(staff, []), set())

    def test_duplicate_teacher_alias_cannot_cross_another_primary_mailbox(self):
        staff = [person(1, 'same@example.invalid'), person(2, 'same@example.invalid', access='coach'),
                 person(3, 'other@example.invalid')]
        accounts = [{'subject_id': 3, 'email': 'same@example.invalid', 'is_active': True}]
        self.assertEqual(teaching_addresses(staff, accounts), {'other@example.invalid'})

    def test_staff_database_outage_reduces_evidence_without_printing_private_error(self):
        with patch('learner_api.models.StaffUser.objects.using', side_effect=DatabaseError('private database detail')):
            self.assertEqual(trusted_teaching_addresses(), (set(), 'teaching_identity_unavailable'))
