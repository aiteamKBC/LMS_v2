"""Real notebook SQL/migration checks on the runner's owned disposable database."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from importlib import import_module
from types import SimpleNamespace
from unittest import TestCase

from django.conf import settings
from django.db import connections, IntegrityError
from django.db.backends.postgresql.base import DatabaseWrapper

from .reading_workspace import read, save


VERSION = 'a' * 64
OTHER_VERSION = 'b' * 64


def payload(revision=0, text='Synthetic private note.'):
    return {'expectedRevision': revision, 'preferences': {'fontSize': 20},
            'notes': [{'id': 'N1', 'quote': 'Synthetic source.', 'note': text, 'colour': 'yellow'}]}


class ReadingWorkspacePostgresTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        db = connections['enrolment']
        expected = getattr(settings, 'OWNED_MODULE_TEST_DATABASE_ID', None)
        if db.vendor != 'postgresql' or not expected:
            raise RuntimeError('Use check_module_activity.py --postgres --reading; no application database is permitted.')
        with db.cursor() as cursor:
            cursor.execute('SELECT system_identifier::text FROM pg_control_system()')
            if cursor.fetchone()[0] != expected:
                raise RuntimeError('The database escaped the verified disposable PostgreSQL container.')
            cursor.execute('CREATE SCHEMA login')
            cursor.execute('CREATE SCHEMA "Learner"')
            cursor.execute('CREATE TABLE login."Login_accounts" (id bigint PRIMARY KEY)')
            cursor.execute('INSERT INTO login."Login_accounts" VALUES (7),(8)')
        # Exercise the actual migration through its canonical default role,
        # on a second connection to the same verified physical test database.
        cls.primary = DatabaseWrapper(deepcopy(db.settings_dict), alias='default')
        cls.primary.ensure_connection()
        migration = import_module('learner_api.migrations.0029_reading_workspace')
        with cls.primary.connection.transaction():
            migration.install(None, SimpleNamespace(connection=cls.primary))

    @classmethod
    def tearDownClass(cls):
        cls.primary.close()
        super().tearDownClass()

    def setUp(self):
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('DELETE FROM "Learner".reading_workspaces')

    def test_round_trip_keeps_owners_and_document_versions_separate(self):
        saved = save(7, 'COMPONENT-A', VERSION, payload())
        self.assertEqual(saved['revision'], 1)
        self.assertEqual(saved['preferences'], {'fontSize': 20})
        self.assertEqual(saved['notes'][0]['note'], 'Synthetic private note.')
        self.assertEqual(read(8, 'COMPONENT-A', VERSION)['notes'], [])
        self.assertEqual(read(7, 'COMPONENT-B', VERSION)['notes'], [])
        other = read(7, 'COMPONENT-A', OTHER_VERSION)
        self.assertEqual(other['notes'], [])
        self.assertEqual([item['version'] for item in other['previousVersions']], [VERSION])
        self.assertEqual(read(8, 'COMPONENT-A', OTHER_VERSION)['previousVersions'], [])

    def test_stale_revision_and_missing_revision_cannot_replace_notes(self):
        first = save(7, 'COMPONENT-A', VERSION, payload())
        self.assertIsNone(save(7, 'COMPONENT-A', VERSION, payload(0, 'Stale overwrite.')))
        self.assertIsNone(save(7, 'MISSING', VERSION, payload(3)))
        self.assertEqual(read(7, 'COMPONENT-A', VERSION), first)
        self.assertEqual(read(7, 'MISSING', VERSION)['revision'], 0)

    def test_preference_changes_preserve_note_creation_and_update_timestamps(self):
        first = save(7, 'COMPONENT-A', VERSION, payload())
        update = payload(1)
        update['preferences']['fontSize'] = 24
        second = save(7, 'COMPONENT-A', VERSION, update)
        self.assertEqual(second['revision'], 2)
        self.assertEqual(second['notes'], first['notes'])
        third = save(7, 'COMPONENT-A', VERSION, payload(2, 'Updated synthetic note.'))
        self.assertEqual(third['notes'][0]['createdAt'], first['notes'][0]['createdAt'])
        self.assertGreater(third['notes'][0]['updatedAt'], first['notes'][0]['updatedAt'])

    def test_two_writers_with_one_revision_have_exactly_one_success(self):
        save(7, 'COMPONENT-A', VERSION, payload())

        def write(text):
            try:
                return save(7, 'COMPONENT-A', VERSION, payload(1, text))
            finally:
                connections['enrolment'].close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(write, ['First synthetic edit.', 'Second synthetic edit.']))
        self.assertEqual(sum(value is not None for value in outcomes), 1)
        saved = read(7, 'COMPONENT-A', VERSION)
        self.assertEqual(saved['revision'], 2)
        self.assertEqual(len(saved['notes']), 1)
        self.assertIn(saved['notes'][0]['note'], ['First synthetic edit.', 'Second synthetic edit.'])

    def test_database_rejects_a_nonexistent_account_without_a_notebook(self):
        with self.assertRaises(IntegrityError):
            save(999, 'COMPONENT-A', VERSION, payload())
        self.assertEqual(read(999, 'COMPONENT-A', VERSION)['revision'], 0)

    def test_migration_rejects_a_different_database_before_running_sql(self):
        migration = import_module('learner_api.migrations.0029_reading_workspace')
        from unittest.mock import Mock
        wrong = SimpleNamespace(vendor='postgresql', alias='default',
            settings_dict={**self.primary.settings_dict, 'NAME': 'unrelated_database'}, cursor=Mock())
        with self.assertRaisesRegex(RuntimeError, 'same database'):
            migration.install(None, SimpleNamespace(connection=wrong))
        wrong.cursor.assert_not_called()
