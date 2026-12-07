"""No-DB tests for ensure_staff_curriculum_profiles.

A tutor/coach created in Users must get its curriculum.tutors/coaches row, reuse
an existing one by email, and report (not raise) a database failure.
"""
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest import TestCase, mock

from django.db import DatabaseError

from learner_api import staff_curriculum_profiles as module


class FakeCursor:
    def __init__(self, existing=None, fail=False):
        # existing: {(table, 'email'|'name'): id}
        self.existing = existing or {}
        self.fail = fail
        self.statements = []
        self._result = None

    def execute(self, sql, params):
        if self.fail:
            raise DatabaseError("boom")
        self.statements.append((sql, params))
        table = "tutors" if '"tutors"' in sql else "coaches"
        self._result = None
        if sql.startswith("select") and "lower(btrim(email))" in sql:
            found = self.existing.get((table, "email"))
            self._result = (found,) if found else None
        elif sql.startswith("select"):
            found = self.existing.get((table, "name"))
            self._result = (found,) if found else None

    def fetchone(self):
        return self._result

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def staff(access="", extra=""):
    return SimpleNamespace(pk=7, email=" Ada@KBC.test ", username="Ada Lovelace",
                           preferred_name="", access=access, access_extra=extra,
                           position="Admin", _state=SimpleNamespace(db="default"))


@contextmanager
def fake_db(cursor):
    connection = SimpleNamespace(vendor="postgresql", cursor=lambda: cursor)
    with mock.patch.object(module, "connections", {"default": connection}), \
            mock.patch.object(module.transaction, "atomic", lambda using=None: nullcontext()), \
            mock.patch("curriculum_api.catalogue.infrastructure.placement_reads.invalidate"):
        yield


class EnsureStaffCurriculumProfilesTests(TestCase):
    def test_coach_access_inserts_a_coaches_row(self):
        cursor = FakeCursor()
        with fake_db(cursor):
            result = module.ensure_staff_curriculum_profiles(staff("coach"))
        self.assertEqual(result["created"], ["coaches"])
        self.assertTrue(result["coachId"].startswith("COACH-"))
        self.assertIsNone(result["tutorId"])
        insert = [s for s in cursor.statements if s[0].startswith("insert")]
        self.assertEqual(len(insert), 1)
        self.assertIn('"curriculum"."coaches"', insert[0][0])
        self.assertEqual(insert[0][1][1:], ["Ada Lovelace", "Ada@KBC.test"])

    def test_tutor_and_coach_grants_both_get_rows(self):
        cursor = FakeCursor()
        with fake_db(cursor):
            result = module.ensure_staff_curriculum_profiles(staff("tutor", "coach,curriculum"))
        self.assertEqual(sorted(result["created"]), ["coaches", "tutors"])

    def test_existing_email_row_is_reused(self):
        cursor = FakeCursor(existing={("tutors", "email"): "TUTOR-OLD"})
        with fake_db(cursor):
            result = module.ensure_staff_curriculum_profiles(staff("tutor"))
        self.assertEqual(result["tutorId"], "TUTOR-OLD")
        self.assertEqual(result["created"], [])
        self.assertFalse(any(s[0].startswith(("insert", "update")) for s in cursor.statements))

    def test_same_name_row_without_email_is_completed_not_duplicated(self):
        cursor = FakeCursor(existing={("coaches", "name"): "COACH-NAMED"})
        with fake_db(cursor):
            result = module.ensure_staff_curriculum_profiles(staff("coach"))
        self.assertEqual(result["coachId"], "COACH-NAMED")
        self.assertTrue(any(s[0].startswith("update") for s in cursor.statements))
        self.assertFalse(any(s[0].startswith("insert") for s in cursor.statements))

    def test_other_access_touches_nothing(self):
        cursor = FakeCursor()
        with fake_db(cursor):
            result = module.ensure_staff_curriculum_profiles(staff("enrolment"))
        self.assertEqual(cursor.statements, [])
        self.assertIsNone(result["error"])

    def test_database_failure_is_reported_not_raised(self):
        with fake_db(FakeCursor(fail=True)):
            result = module.ensure_staff_curriculum_profiles(staff("coach"))
        self.assertIsNone(result["coachId"])
        self.assertIn("could not be created", result["error"])
