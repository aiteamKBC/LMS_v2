"""Synthetic, database-free restoration configuration regression tests."""
import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from django.core.management.base import CommandError
from django.test import SimpleTestCase

from audit_api.evidence_restoration import FIELDS, guarded_sql, load_manifest, validate_target
from audit_api.management.commands.reconcile_accepted_assignment_files import PREVIEW_SQL, UPDATE_SQL


class EvidenceRestorationTests(SimpleTestCase):
    def setUp(self):
        self.row = dict(zip(FIELDS, (101, 42, 7, 'File', 'synthetic.pdf', 'Accepted', 60)))
        self.manifest = {'version': 1, 'database': 'synthetic', 'branch_id': 'synthetic-branch',
                         'records': [{'before': None, 'after': self.row}]}

    def load(self, manifest, digest=None):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'manifest.json'
            raw = json.dumps(manifest).encode()
            path.write_bytes(raw)
            return load_manifest(path, digest or hashlib.sha256(raw).hexdigest())

    def test_no_configuration_preserves_normal_reconciliation(self):
        self.assertIsNone(load_manifest(None, None))
        self.assertEqual(guarded_sql(UPDATE_SQL, None), (UPDATE_SQL, []))

    def test_valid_manifest_loads(self):
        self.assertEqual(self.load(self.manifest), self.manifest)

    def test_tampering_fails_closed(self):
        with self.assertRaises(CommandError):
            self.load(self.manifest, '0'*64)

    def test_missing_file_fails_closed(self):
        with self.assertRaises(CommandError):
            load_manifest('missing-restoration-manifest', '0'*64)

    def test_partial_configuration_fails_closed(self):
        with self.assertRaises(CommandError):
            load_manifest(None, '0'*64)

    def test_duplicate_ids_rejected(self):
        self.manifest['records'] *= 2
        with self.assertRaises(CommandError):
            self.load(self.manifest)

    def test_wrong_owner_baseline_rejected(self):
        self.manifest['records'][0]['before'] = {**self.row, 'learner_id': 99}
        with self.assertRaises(CommandError):
            self.load(self.manifest)

    def test_missing_projection_field_rejected(self):
        del self.row['spent_time']
        with self.assertRaises(CommandError):
            self.load(self.manifest)

    def test_wrong_branch_rejected(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = ('synthetic', 'other-branch')
        with self.assertRaises(CommandError):
            validate_target(cursor, self.manifest)

    def test_right_branch_passes(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = ('synthetic', 'synthetic-branch')
        validate_target(cursor, self.manifest)

    def test_preview_and_update_share_bound_provenance_selection(self):
        preview, params = guarded_sql(PREVIEW_SQL, self.manifest)
        update, other_params = guarded_sql(UPDATE_SQL, self.manifest)
        self.assertEqual(preview.split('    )')[0], update.split('    )')[0])
        self.assertEqual(params, other_params)
        self.assertNotIn('synthetic.pdf', preview)
        self.assertIn('else to_jsonb(e)', update)
