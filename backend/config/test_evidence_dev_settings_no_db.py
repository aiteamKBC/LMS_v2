"""Dev opt-in settings gates without importing real settings or credentials."""
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from unittest import TestCase
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import CommandError


class EvidenceDevSettingsTests(TestCase):
    def load(self, *, environment='dev', sha=None, manifest=None, error=None):
        expected = '22bf4e8ff894c35494691faa14c2235428663c036db721dc6794f3939dfa6e0c'
        values = {'EVIDENCE_RESTORATION_ENVIRONMENT': environment,
                  'EVIDENCE_RESTORATION_MANIFEST': '/private/synthetic-manifest.json',
                  'EVIDENCE_RESTORATION_SHA256': expected if sha is None else sha}
        base = ModuleType('config.settings')
        base.SECRET_KEY = 'synthetic'
        manifest = manifest if manifest is not None else {
            'database': 'neondb', 'branch_id': 'br-raspy-sky-abvs8lq9', 'records': [None] * 1433}
        spec = importlib.util.spec_from_file_location(
            'config.settings_evidence_dev', Path(__file__).with_name('settings_evidence_dev.py'))
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'config.settings': base}), \
                patch.dict('os.environ', values, clear=True), \
                patch('audit_api.evidence_restoration.load_manifest', return_value=manifest,
                      side_effect=error) as loader:
            spec.loader.exec_module(module)
            loader.assert_called_once_with(values['EVIDENCE_RESTORATION_MANIFEST'], expected)
        return module

    def test_reviewed_dev_manifest_is_loaded(self):
        self.assertEqual(self.load().EVIDENCE_RESTORATION_MANIFEST, '/private/synthetic-manifest.json')

    def test_missing_or_production_marker_is_rejected(self):
        for marker in ['', 'production', 'Dev']:
            with self.subTest(marker=marker), self.assertRaises(ImproperlyConfigured):
                self.load(environment=marker)

    def test_missing_or_unreviewed_hash_is_rejected(self):
        for sha in ['', '0' * 64]:
            with self.subTest(sha=sha), self.assertRaises(ImproperlyConfigured):
                self.load(sha=sha)

    def test_unreadable_or_invalid_manifest_fails_closed(self):
        with self.assertRaises(CommandError):
            self.load(error=CommandError('Invalid synthetic manifest'))

    def test_other_database_or_branch_is_rejected(self):
        for database, branch in [('other', 'br-raspy-sky-abvs8lq9'), ('neondb', 'other')]:
            with self.subTest(database=database, branch=branch), self.assertRaises(ImproperlyConfigured):
                self.load(manifest={'database': database, 'branch_id': branch, 'records': [None] * 1433})

    def test_incomplete_manifest_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            self.load(manifest={'database': 'neondb', 'branch_id': 'br-raspy-sky-abvs8lq9', 'records': []})
