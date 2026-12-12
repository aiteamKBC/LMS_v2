"""Actual directory SQL against isolated schemas; no application database."""
from contextlib import contextmanager
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from django.db import DatabaseError
from coach_api import directory_roster, identities


class Cursor:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params):
        self.cursor = self.connection.execute(sql.replace('%s', '?'), params)

    def fetchall(self):
        return self.cursor.fetchall()


class DirectoryRosterTests(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            ATTACH DATABASE ':memory:' AS curriculum;
            CREATE TABLE curriculum.coaches (id text,name text,email text,staff_user_id integer,
                staff_uuid text,staff_status text,coach_access_enabled boolean,directory_visible boolean);
            INSERT INTO curriculum.coaches VALUES
              ('a','Current Coach Name',' COACH@EXAMPLE.TEST ',4,'uuid-a','FullUser',1,1),
              ('b','Other Coach','other@example.test',2,'uuid-b','FullUser',1,1),
              ('c','Secondary Coach','secondary@example.test',3,'uuid-c','FullUser',1,0),
              ('d','No staff account','unlinked@example.test',NULL,NULL,NULL,0,0),
              ('e','Revoked Coach','revoked@example.test',5,'uuid-e','FullUser',0,0);
        ''')

    @contextmanager
    def cursor(self):
        yield Cursor(self.db)

    def read(self):
        with patch.object(identities, 'connections', {'isolated': self}):
            return directory_roster.directory_staff_rows('isolated')

    def test_coach_display_names_preserve_authorised_accounts_and_normalised_ownership(self):
        rows = self.read()
        self.assertEqual(rows, [
            {'id': 4, 'username': 'Current Coach Name', 'email': 'coach@example.test',
             'staff_email_key': 'coach@example.test'},
            {'id': 2, 'username': 'Other Coach', 'email': 'other@example.test',
             'staff_email_key': 'other@example.test'},
        ])

    def test_revocation_removes_the_profile_without_querying_staff(self):
        self.db.execute("UPDATE curriculum.coaches SET coach_access_enabled=0 WHERE id='b'")
        self.assertEqual([row['id'] for row in self.read()], [4])

    def test_duplicate_coach_email_does_not_choose_an_arbitrary_profile(self):
        self.db.execute("INSERT INTO curriculum.coaches VALUES ('f','Duplicate',' COACH@EXAMPLE.TEST ',6,'uuid-f','FullUser',1,1)")
        with self.assertRaises(DatabaseError):
            self.read()

    def test_empty_authorised_roster_does_not_expose_placement_only_coaches(self):
        self.db.execute("UPDATE curriculum.coaches SET coach_access_enabled=0")
        self.assertEqual(self.read(), [])

    def test_secondary_grant_is_valid_for_own_workspace_but_not_primary_directory(self):
        with patch.object(identities, 'connections', {'isolated': self}):
            coach = identities.coach_for_staff(3, using='isolated')
        self.assertEqual(coach.email, 'secondary@example.test')
        self.assertFalse(coach.directory_visible)
        self.assertNotIn(3, [row['id'] for row in self.read()])

    def test_unknown_revoked_and_placement_only_records_cannot_authorise_a_caller(self):
        with patch.object(identities, 'connections', {'isolated': self}):
            self.assertIsNone(identities.coach_for_staff(5, using='isolated'))
            self.assertIsNone(identities.coach_for_staff(999, using='isolated'))
            self.assertIsNone(identities.coach_for_email('unlinked@example.test', using='isolated'))

    def test_missing_identity_does_not_enumerate_coaches(self):
        with patch.object(identities, 'coach_identities') as query:
            for value in (None,0,-1,True,''):
                self.assertIsNone(identities.coach_for_staff(value))
            self.assertIsNone(identities.coach_for_email(' '))
        query.assert_not_called()

    def test_email_match_is_normalised_and_retains_the_shared_subject_id(self):
        with patch.object(identities, 'connections', {'isolated': self}):
            coach = identities.coach_for_email(' COACH@EXAMPLE.TEST ', using='isolated')
        self.assertEqual((coach.id, coach.coach_id), (4, 'a'))
