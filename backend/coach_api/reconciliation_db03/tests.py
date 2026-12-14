"""Offline acceptance for proposed graph, policy and definition assertions."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import types
import unittest

from django.db import models
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.questioner import NonInteractiveMigrationQuestioner
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.state import ModelState, ProjectState
from django.apps import apps
from django.test.utils import isolate_apps

from .plan import build_candidate, canonical_target, check_history, proposed_models_source, KEYS, CANDIDATE, CompatibilityBlocked
from .schema_contract import compare, assert_verified

ROOT = Path(__file__).resolve().parent


class ReconciliationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.applied = json.loads((ROOT / 'dev_history.json').read_text())['applied']
        cls.original, cls.proposed, cls.candidate, cls.target = build_candidate(cls.applied)
        cls.schema = json.loads((ROOT / 'dev_schema.json').read_text())

    def test_original_graph_and_all_pending_files_remain_discoverable(self):
        self.assertEqual(len(KEYS), 22)
        self.assertTrue(KEYS <= self.original.disk_migrations.keys())
        self.assertNotIn(CANDIDATE, MigrationLoader(None).disk_migrations)

    def test_no_original_migration_file_changed(self):
        for name, expected in json.loads((ROOT / 'source_hashes.json').read_text()).items():
            self.assertEqual(hashlib.sha256((ROOT.parents[2] / name).read_bytes()).hexdigest(), expected, name)

    def test_candidate_has_zero_sql_and_no_replaces_history_shortcut(self):
        self.assertEqual(self.candidate.operations[0].database_operations, [])
        self.assertFalse(self.candidate.replaces)
        self.assertEqual(self.proposed.detect_conflicts(), {})

    def test_candidate_reaches_exact_target_state(self):
        result = MigrationAutodetector(self.proposed.project_state(), self.target.clone(),
                                      NonInteractiveMigrationQuestioner())._detect_changes()
        self.assertEqual(result, {})

    def test_every_applied_pending_migration_blocks_retirement(self):
        for key in KEYS:
            with self.subTest(key=key), self.assertRaises(CompatibilityBlocked):
                check_history([*self.applied, key])

    def test_applied_history_keeps_every_available_original_node(self):
        present = set(map(tuple, self.applied)) & self.original.disk_migrations.keys()
        self.assertTrue(present <= self.proposed.disk_migrations.keys())
        for key in present:
            self.assertEqual(self.proposed.disk_migrations[key].dependencies,
                             self.original.disk_migrations[key].dependencies)

    def test_no_obsolete_completion_or_duplicate_owner_columns_in_target(self):
        for name in ('coachingcompletionsession','coachingcompletiondigest','coachingcompletionreminder','coachdashboardsnapshot'):
            self.assertNotIn(('coach_api', name), self.target.models)
        for name in ('coachmanualattendance','coachattendancesourceadjustment'):
            model = self.target.models['coach_api', name]
            self.assertIsNone(model.fields['learner_profile_link'].get_attname_column()[1])

    def test_signature_history_and_nullable_set_null_relationship(self):
        signature = self.target.models['coach_api','migratedreviewsignature']
        link = signature.fields['signer_account_link']
        self.assertIs(link.remote_field.on_delete, models.SET_NULL)
        self.assertTrue(link.null)
        self.assertTrue({'signer_account_id','signer_name','signer_email','signature','signed_at'} <= signature.fields.keys())
        self.assertIn('coach_signature_account_snapshot_ck', {c.name for c in signature.options['constraints']})

    def test_optional_notification_readers_keep_unmanaged_models(self):
        for name in ('unmatchedattendancenotice','unmatchedattendancesettings'):
            self.assertFalse(self.target.models['coach_api',name].options['managed'])

    def test_no_duplicate_review_unique_or_color_index(self):
        overlay = self.target.models['coach_api','importedreviewinstance']
        names = {c.name for c in overlay.options['constraints']}
        self.assertIn('imported_review_coach_event_uniq', names)
        self.assertNotIn('coach_imported_review_owner_event_ci_unique', names)
        self.assertEqual(self.target.models['coach_api','coachcalendarcolorpreference'].options['indexes'], [])

    def test_physical_learner_identifiers_use_existing_bigint(self):
        for (app, name), model in self.target.models.items():
            if app == 'coach_api' and 'learner_profile_id' in model.fields:
                expected = models.IntegerField if name == 'coachcalendarevent' else models.BigIntegerField
                self.assertIs(type(model.fields['learner_profile_id']), expected, name)

    def test_proposed_learner_identity_types_match_captured_dev_columns(self):
        columns = {(row['schema'],row['table'],row['column']):row for row in self.schema['columns']}
        for (app,name), model in self.target.models.items():
            if app != 'coach_api' or 'learner_profile_id' not in model.fields:
                continue
            table = model.options['db_table'].replace('"','').split('.')
            self.assertEqual(len(table),2,name)
            expected = 'integer' if type(model.fields['learner_profile_id']) is models.IntegerField else 'bigint'
            self.assertEqual(columns[(*table,'learner_id')]['type'],expected,name)

    def test_proposed_runtime_patch_parses_and_keeps_claim_readers_untouched(self):
        source = (ROOT.parent / 'models.py').read_text(encoding='utf-8')
        proposed = proposed_models_source(source)
        ast.parse(proposed)
        self.assertIn('on_delete=models.SET_NULL', proposed)
        self.assertNotIn('coach_imported_review_owner_event_ci_unique', proposed)
        self.assertIn('class ImportedMeetingOwnership', proposed)
        self.assertEqual(source, (ROOT.parent / 'models.py').read_text(encoding='utf-8'))

    def test_runtime_patch_and_proposed_state_adjustments_agree(self):
        source = proposed_models_source((ROOT.parent / 'models.py').read_text(encoding='utf-8'))
        expected = canonical_target(ProjectState.from_apps(apps))
        actual = ProjectState.from_apps(apps)
        with isolate_apps() as isolated:
            namespace = {'__name__':'coach_api.models_proposal','__package__':'coach_api'}
            exec(compile(source,'models_proposal','exec'), namespace)
            for name, model in isolated.all_models['coach_api'].items():
                actual.models['coach_api',name] = ModelState.from_model(model)
        result = MigrationAutodetector(expected,actual,NonInteractiveMigrationQuestioner())._detect_changes()
        self.assertEqual(result, {})

    def test_inactive_artifact_refuses_application_and_reversal(self):
        module = types.ModuleType('proposal')
        exec(compile((ROOT/'canonical_state.py.txt').read_text(), 'proposal', 'exec'), module.__dict__)
        candidate = module.Migration('proposal','coach_api')
        for name in ('apply','unapply'):
            with self.assertRaises(RuntimeError):
                getattr(candidate,name)(None,None)

    def test_definition_contract_detects_semantic_changes_not_only_names(self):
        self.assertEqual(compare(self.schema,self.schema), [])
        for group, field in [('functions','prosrc'),('triggers','definition'),('indexes','definition'),('constraints','definition')]:
            changed = copy.deepcopy(self.schema)
            changed[group][0][field] += ' changed'
            self.assertTrue(compare(self.schema,changed), group)

    def test_definition_contract_rejects_disabled_trigger_invalid_index_and_missing_object(self):
        for group, field, value in [('triggers','tgenabled','D'),('indexes','indisvalid',False),('constraints','convalidated',False)]:
            changed=copy.deepcopy(self.schema);changed[group][0][field]=value
            self.assertTrue(compare(self.schema,changed))
        changed=copy.deepcopy(self.schema);changed['functions'].pop()
        self.assertTrue(compare(self.schema,changed))

    def test_definition_contract_rejects_other_branch(self):
        with self.assertRaises(ValueError):
            assert_verified(self.schema,self.schema,branch_id='unverified')
