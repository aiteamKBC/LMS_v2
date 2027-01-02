"""Synthetic, database-free tests of scoped historical reader activation."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from learner_api import verified_month_allocations as policy


class VerifiedMonthAllocationTests(unittest.TestCase):
    def setUp(self):
        self.entry = dict(id=1, learner_id=2, kind='extra_activity', source_system='extra_activities',
            source_activity_id='extra:synthetic', source_attempt_key=None, canonical_activity_key='synthetic',
            actual_seconds=3600, reporting_month='2026-10', accepted=True, deleted_at=None,
            submitted_at='2026-11-02T10:00:00+00:00', declared_completed_at='2026-11-01T10:00:00+00:00')
        endpoint = policy.DEV_ENDPOINT + '-pooler.eu-west-2.aws.neon.tech'
        self.settings = SimpleNamespace(DATABASES={alias:{'HOST':endpoint} for alias in ('default','enrolment')})
        self.addCleanup(policy.installed_policy.cache_clear)

    def matches(self, entry):
        with patch.object(policy, 'installed_policy', return_value={policy.identity_digest(self.entry,compact=True):policy.identity_digest(self.entry)}), \
             patch('django.conf.settings', self.settings):
            return policy.preserves_stored_month(entry)

    def test_exact_record_is_repeatable_without_mutating_evidence(self):
        before = deepcopy(self.entry)
        self.assertTrue(self.matches(self.entry))
        self.assertTrue(self.matches(self.entry))
        self.assertEqual(self.entry, before)

    def test_other_records_and_changed_evidence_are_excluded(self):
        for field, value in [('id',3),('learner_id',4),('actual_seconds',3601),
                             ('source_activity_id','extra:other'),('accepted',False),
                             ('deleted_at','2026-12-01'),('reporting_month','2026-11'),
                             ('submitted_at','2026-11-03T10:00:00+00:00')]:
            with self.subTest(field=field):
                self.assertFalse(self.matches({**self.entry,field:value}))

    def test_policy_cannot_activate_on_other_database_or_mixed_aliases(self):
        self.settings.DATABASES['enrolment']['HOST']='other-environment.example'
        self.assertFalse(self.matches(self.entry))

    def test_equivalent_database_timestamp_and_numeric_types_match(self):
        entry = {**self.entry,'actual_seconds':3600.0,'id':'1',
                 'submitted_at':datetime(2026,11,2,10,tzinfo=timezone.utc)}
        self.assertTrue(self.matches(entry))

    def test_actual_compact_reader_fields_match_without_expanding_scope(self):
        from learner_api.catalogue_fact_encoding import PROGRESS_FIELDS
        compact={key:value for key,value in self.entry.items() if key in PROGRESS_FIELDS}
        self.assertTrue(self.matches(compact))
        self.assertFalse(self.matches({**compact,'learner_id':3}))
        self.assertFalse(self.matches({**compact,'id':3}))
        self.assertFalse(self.matches({**compact,'actual_seconds':3601}))

    def test_partial_lineage_fails_closed(self):
        partial={key:value for key,value in self.entry.items() if key!='canonical_activity_key'}
        self.assertFalse(self.matches(partial))

    def test_absent_policy_preserves_behavior_and_invalid_policy_fails(self):
        with TemporaryDirectory() as folder, \
             patch.object(policy,'POLICY_PATH',Path(folder)/'policy.json'), \
             patch.object(policy,'ADDITIONAL_POLICY_PATH',Path(folder)/'additional.json'):
            policy.installed_policy.cache_clear()
            self.assertEqual(policy.installed_policy(), {})
            policy.POLICY_PATH.write_text(json.dumps({'entry_sha256':[]}),encoding='utf-8')
            policy.installed_policy.cache_clear()
            with self.assertRaises(ValueError):
                policy.installed_policy()
