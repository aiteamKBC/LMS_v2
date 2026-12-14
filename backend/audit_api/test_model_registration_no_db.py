"""Model discovery must preserve the active MRE reader without database IO."""
import sys
import unittest
from unittest.mock import patch

from django.apps import apps
from . import models
from .learner_log_models import MreActivity, AuditDatabaseManager


class MreRegistrationTests(unittest.TestCase):
    def test_discovery_without_url_import(self):
        self.assertNotIn('audit_api.urls', sys.modules)
        self.assertIs(apps.get_model('audit_api', 'MreActivity'), MreActivity)
        self.assertIs(models.MreActivity, MreActivity)

    def test_existing_unmanaged_storage(self):
        self.assertFalse(MreActivity._meta.managed)
        self.assertEqual(MreActivity._meta.db_table, '"Audit"."mre"')
        self.assertEqual(MreActivity._meta.pk.column, 'plan_id')
        self.assertIsInstance(MreActivity.objects, AuditDatabaseManager)

    def test_reader_keeps_request_database_routing(self):
        for alias in ('audit', 'audit_clone'):
            with self.subTest(alias=alias), patch(
                'audit_api.learner_log_models.resolve', return_value=alias
            ) as resolve:
                self.assertEqual(MreActivity.objects.all().db, alias)
                resolve.assert_called_once_with('audit')
