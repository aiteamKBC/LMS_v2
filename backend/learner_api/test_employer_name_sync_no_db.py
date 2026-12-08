"""The learner's employer name follows the linked employer record.

Progress Review invitations go to the employer in "Employer_id", while the
learner dashboard showed the free-text "Employer" name. When the two were
written independently a learner could show one employer and invite another.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from learner_api import dashboard_header
from learner_api.mappers import ValidationError, sync_employer_name
from learner_api.models import Employer


def _employers(*records):
    by_id = {record.pk: record for record in records}

    def lookup(pk=None, **_kwargs):
        found = by_id.get(int(pk))
        return SimpleNamespace(only=lambda *_fields: SimpleNamespace(first=lambda: found))

    return patch.object(Employer.objects, "filter", side_effect=lookup)


CURRENT = SimpleNamespace(pk=7, full_name="Current Employer")
PREVIOUS = SimpleNamespace(pk=3, full_name="Previous Employer")


class SyncEmployerNameTests(SimpleTestCase):
    def test_name_is_taken_from_the_linked_employer(self):
        fields = {"employer_id": 7, "employer": "Previous Employer"}
        with _employers(CURRENT):
            sync_employer_name(fields)
        self.assertEqual(fields["employer"], "Current Employer")

    def test_name_is_filled_when_only_the_id_is_sent(self):
        fields = {"employer_id": 7}
        with _employers(CURRENT):
            sync_employer_name(fields, SimpleNamespace(employer_id=3))
        self.assertEqual(fields, {"employer_id": 7, "employer": "Current Employer"})

    def test_unknown_employer_id_is_rejected(self):
        with _employers(CURRENT), self.assertRaisesMessage(ValidationError, "Unknown employerId: 99"):
            sync_employer_name({"employer_id": 99})

    def test_clearing_the_link_keeps_the_name_sent(self):
        fields = {"employer_id": None, "employer": ""}
        with _employers(CURRENT) as lookup:
            sync_employer_name(fields, SimpleNamespace(employer_id=7))
        self.assertEqual(fields, {"employer_id": None, "employer": ""})
        lookup.assert_not_called()

    def test_name_contradicting_the_existing_link_is_rejected(self):
        with _employers(PREVIOUS), self.assertRaisesMessage(ValidationError, "Choose the employer"):
            sync_employer_name({"employer": "Someone Else"}, SimpleNamespace(employer_id=3))

    def test_name_matching_the_existing_link_is_accepted(self):
        fields = {"employer": "Previous Employer"}
        with _employers(PREVIOUS):
            sync_employer_name(fields, SimpleNamespace(employer_id=3))
        self.assertEqual(fields, {"employer": "Previous Employer"})

    def test_unlinked_learner_keeps_free_text_name(self):
        fields = {"employer": "Typed Employer"}
        with _employers() as lookup:
            sync_employer_name(fields, SimpleNamespace(employer_id=None))
        self.assertEqual(fields, {"employer": "Typed Employer"})
        lookup.assert_not_called()

    def test_writes_without_employer_fields_do_nothing(self):
        fields = {"phone": "0123"}
        with _employers() as lookup:
            sync_employer_name(fields, SimpleNamespace(employer_id=3))
        self.assertEqual(fields, {"phone": "0123"})
        lookup.assert_not_called()


class DashboardHeaderEmployerTests(SimpleTestCase):
    def identity(self, **source_fields):
        source = SimpleNamespace(
            id=101, username="Learner Test", programme="Programme", onboarding_status="",
            cohort="dev", organization="Org", learner_start_date="", learner_end_date="",
            aptem_id=None, **source_fields,
        )
        with patch.object(dashboard_header, "programme_status", return_value="Active"), \
                patch.object(dashboard_header, "_group_dates", return_value=(None, None, None)), \
                patch.object(dashboard_header, "_first_session_unlocked", return_value=True), \
                patch.object(dashboard_header, "access_gate", return_value=None), \
                patch.object(dashboard_header, "learning_access", return_value=None), \
                patch.object(dashboard_header, "student_activity_available", return_value=False):
            return dashboard_header.header_identity(source, minimal=True)

    def test_header_shows_the_linked_employer_not_the_stale_name(self):
        with _employers(CURRENT):
            identity = self.identity(employer="Previous Employer", employer_id=7)
        self.assertEqual(identity["employer"], "Current Employer")

    def test_header_falls_back_to_the_stored_name_without_a_link(self):
        with _employers() as lookup:
            identity = self.identity(employer="Typed Employer", employer_id=None)
        self.assertEqual(identity["employer"], "Typed Employer")
        lookup.assert_not_called()
