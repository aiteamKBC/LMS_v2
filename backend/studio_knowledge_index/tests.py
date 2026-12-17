"""Migration ownership/routing guards; no database or provider access."""
import importlib
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock
from learner_api.routers import EnrolmentRouter

MIGRATION = importlib.import_module('studio_knowledge_index.migrations.0001_initial')


class MigrationRoutingTests(unittest.TestCase):
    def test_only_default_owns_the_new_migrations(self):
        router = EnrolmentRouter()
        for alias in ('default', 'enrolment', 'audit', 'audit_clone', 'kbc_attendance', 'other'):
            self.assertEqual(router.allow_migrate(alias, 'studio_knowledge_index'), alias == 'default')

    def test_existing_learner_schema_routes_are_preserved(self):
        router = EnrolmentRouter()
        self.assertFalse(router.allow_migrate('default', 'learner_api'))
        self.assertTrue(router.allow_migrate('default', 'learner_api', learner_schema_migration=True))
        self.assertFalse(router.allow_migrate('enrolment', 'learner_api', learner_schema_migration=True))
        self.assertEqual(router.db_for_read(NS(_meta=NS(app_label='learner_api'))), 'enrolment')
        self.assertEqual(router.db_for_write(NS(_meta=NS(app_label='learner_api'))), 'enrolment')
        self.assertIsNone(router.allow_migrate('default', 'coach_api'))

    def test_wrong_alias_engine_or_version_fail_before_database_access(self):
        for alias, vendor, version in [('enrolment','postgresql',180000),('default','sqlite',0),('default','postgresql',150000)]:
            db = NS(alias=alias, vendor=vendor, pg_version=version, cursor=Mock())
            with self.subTest(alias=alias, vendor=vendor, version=version), self.assertRaises(RuntimeError):
                MIGRATION.preflight(None, NS(connection=db))
            db.cursor.assert_not_called()
