"""No-DB tests for sync_staff_curriculum_profiles.

A staff email/name edit must reach the curriculum.tutors/coaches rows found by
the old email, and must not move a row shared with another staff account or
create a second row for the new email.
"""
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest import TestCase, mock

from django.db import DatabaseError

from learner_api import staff_curriculum_profiles as module


class FakeCursor:
    """rows: {table: {id: email}}; shared: other Staff_users rows on the old email."""

    def __init__(self, rows=None, shared=0, fail=False):
        self.rows = rows or {}
        self.shared = shared
        self.fail = fail
        self.updates = []
        self._result = []

    def execute(self, sql, params):
        if self.fail:
            raise DatabaseError("boom")
        if 'enrolment."Staff_users"' in sql:
            self._result = [(self.shared,)]
            return
        table = "tutors" if '"tutors"' in sql else "coaches"
        rows = self.rows.get(table, {})
        if sql.startswith("update"):
            self.updates.append((table, sql, params))
            self._result = []
        elif "not (id = any" in sql:
            email, ids = params
            self._result = [(1,)] if any(
                rid not in ids and e.lower() == email.lower() for rid, e in rows.items()) else []
        else:
            self._result = [(rid,) for rid, e in rows.items() if e.lower() == params[0].lower()]

    def fetchone(self):
        return self._result[0] if self._result else None

    def fetchall(self):
        return self._result

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def staff(email="new@kbc.test", username="Ada Lovelace"):
    return SimpleNamespace(pk=7, email=email, username=username, preferred_name="",
                           _state=SimpleNamespace(db="default"))


@contextmanager
def fake_db(cursor):
    connection = SimpleNamespace(vendor="postgresql", cursor=lambda: cursor)
    with mock.patch.object(module, "connections", {"default": connection}), \
            mock.patch.object(module.transaction, "atomic", lambda using=None: nullcontext()), \
            mock.patch("curriculum_api.catalogue.infrastructure.placement_reads.invalidate"):
        yield


class SyncStaffCurriculumProfilesTests(TestCase):
    def test_email_and_name_follow_to_both_tables(self):
        cursor = FakeCursor(rows={"tutors": {"T1": "old@kbc.test"}, "coaches": {"C1": "OLD@kbc.test"}})
        with fake_db(cursor):
            result = module.sync_staff_curriculum_profiles(
                staff(), old_email="old@kbc.test", old_name="Ada King")
        self.assertEqual(sorted(result["updated"]), ["coaches", "tutors"])
        for _table, sql, params in cursor.updates:
            self.assertIn("email = %s", sql)
            self.assertIn("name = %s", sql)
            self.assertEqual(params[:2], ["new@kbc.test", "Ada Lovelace"])

    def test_name_only_change_keeps_email(self):
        cursor = FakeCursor(rows={"coaches": {"C1": "same@kbc.test"}})
        with fake_db(cursor):
            result = module.sync_staff_curriculum_profiles(
                staff(email="same@kbc.test"), old_email="same@kbc.test", old_name="Ada King")
        self.assertEqual(result["updated"], ["coaches"])
        _table, sql, params = cursor.updates[0]
        self.assertNotIn("email = %s", sql)
        self.assertEqual(params[0], "Ada Lovelace")

    def test_row_shared_with_another_staff_account_is_left_alone(self):
        cursor = FakeCursor(rows={"coaches": {"C1": "old@kbc.test"}}, shared=1)
        with fake_db(cursor):
            result = module.sync_staff_curriculum_profiles(
                staff(), old_email="old@kbc.test", old_name="Ada King")
        self.assertEqual(cursor.updates, [])
        self.assertEqual(result["updated"], [])
        self.assertEqual(len(result["skipped"]), 1)

    def test_new_email_already_on_another_row_does_not_duplicate(self):
        cursor = FakeCursor(rows={"coaches": {"C1": "old@kbc.test", "C2": "new@kbc.test"}})
        with fake_db(cursor):
            result = module.sync_staff_curriculum_profiles(
                staff(), old_email="old@kbc.test", old_name="Ada King")
        _table, sql, _params = cursor.updates[0]
        self.assertNotIn("email = %s", sql)  # name still follows
        self.assertIn("name = %s", sql)
        self.assertIn("new@kbc.test", result["skipped"][0])

    def test_nothing_changed_touches_nothing(self):
        cursor = FakeCursor(rows={"coaches": {"C1": "new@kbc.test"}})
        with fake_db(cursor):
            result = module.sync_staff_curriculum_profiles(
                staff(), old_email="NEW@kbc.test", old_name="Ada Lovelace")
        self.assertEqual(cursor.updates, [])
        self.assertEqual(result, {"updated": [], "skipped": [], "error": None})

    def test_no_curriculum_row_touches_nothing(self):
        cursor = FakeCursor()
        with fake_db(cursor):
            result = module.sync_staff_curriculum_profiles(
                staff(), old_email="old@kbc.test", old_name="Ada King")
        self.assertEqual(cursor.updates, [])
        self.assertEqual(result["updated"], [])

    def test_database_failure_is_reported_not_raised(self):
        with fake_db(FakeCursor(fail=True)):
            result = module.sync_staff_curriculum_profiles(
                staff(), old_email="old@kbc.test", old_name="Ada King")
        self.assertIn("could not be updated", result["error"])
