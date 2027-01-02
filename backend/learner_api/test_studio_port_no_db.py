"""Studio/main compatibility checks; the runner forbids database and network I/O."""
import importlib
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from django.test import override_settings

from learner_api import dashboard_weekly, studio_scope, time_tracking
from old_otjh.service import ServiceError


class StudioPortTests(TestCase):
    def setUp(self):
        self.source = SimpleNamespace(pk=42, _canonical_training_plan=[{'moduleId': 'M1'}])
        self.profile = SimpleNamespace(pk=7, enrolment_id=42)
        self.owner = {'id': 7, 'learner_type': 'commercial'}
        self.enterContext(patch('learner_api.studio_eligibility.require_studio_module', return_value='M1'))
        self.payload = {
            'id': '42', 'modules': [{'id': 'M1', 'title': 'Synthetic module'}],
            'weeks': [{'id': 'slot:M1:2', 'weekId': 'W2', 'moduleId': 'M1',
                       'kind': 'live-session', 'slotNumber': 2}],
            'selectedWeek': {'weekId': 'slot:M1:2', 'activities': []},
        }
        self.enterContext(patch.object(dashboard_weekly.canonical_learning, 'require_profile', return_value=self.owner))
        self.enterContext(patch.object(dashboard_weekly, 'learner_profile_for_source', return_value=self.profile))
        self.read = self.enterContext(patch.object(dashboard_weekly, 'read_weekly_learning', side_effect=lambda *a, **k: deepcopy(self.payload)))

    def test_default_weekly_contract_is_unchanged(self):
        with patch.object(studio_scope, 'add_week_presentation') as presentation:
            result = dashboard_weekly.read_dashboard_weekly(self.source, 42)
        self.assertEqual(result, self.payload)
        presentation.assert_not_called()
        self.assertTrue(self.read.call_args.kwargs['include_actions'])

    def test_studio_explicit_week_keeps_module_rail_and_scoped_metadata(self):
        with patch.object(studio_scope, 'add_week_presentation') as presentation:
            dashboard_weekly.read_dashboard_weekly(self.source, 42,
                module_id='M1', week_id='slot:M1:2', home_projection=True, module_navigation=True)
        self.assertTrue(self.read.call_args.kwargs['include_weeks'])
        self.assertEqual(self.read.call_args.args[1], 'M1:2')
        self.assertTrue(self.read.call_args.kwargs['home_projection'])
        presentation.assert_not_called()  # Canonical Weekly supplies the metadata.

    def test_unassigned_or_ambiguous_physical_week_is_refused(self):
        for weeks in ([], self.payload['weeks'] * 2):
            self.payload['weeks'] = weeks
            with self.assertRaises(ServiceError):
                dashboard_weekly.read_dashboard_weekly(self.source, 42,
                    module_id='M1', physical_week_id='W2', home_projection=True)

    def test_foreign_profile_cannot_reach_studio_reader(self):
        self.profile.enrolment_id = 99
        with self.assertRaises(ServiceError):
            dashboard_weekly.read_dashboard_weekly(self.source, 42, home_projection=True)
        self.read.assert_not_called()

    def test_owned_timing_is_required_and_legacy_drafts_remain_for_review(self):
        options = dict(activity_kind='component', activity_id='C1',
            learner_kind='commercial', learner_id=42, counting_mode='visible_page')
        legacy = time_tracking.issue_tracking_session(**options)
        with patch('learner_api.owned_timing.evidence') as evidence:
            with self.assertRaises(time_tracking.TrackingSessionError) as rejected:
                time_tracking.verify_tracking_session(legacy['trackingToken'],
                    **{k: v for k, v in options.items() if k != 'counting_mode'}, claimed_seconds=0)
        self.assertEqual(rejected.exception.code, 'legacy_timing_review_required')
        evidence.assert_not_called()
        # SQL atomicity is exercised on the isolated PostgreSQL fixture; this
        # no-I/O contract test checks the new boundary without opening a DB.
        with patch('django.db.transaction.atomic') as atomic, \
             patch('learner_api.owned_timing.start', return_value={'timingProtocol': 1}) as start:
            current = time_tracking.issue_tracking_session(**options, ownership=True)
        atomic.assert_called_once_with(using='enrolment')
        self.assertEqual(current['timingProtocol'], 1)
        self.assertEqual(start.call_args.args[1]['ownershipVersion'], 1)

    def test_feature_modules_import_with_main_dependencies(self):
        for name in ('studio_guidance', 'studio_points', 'studio_quiz',
                     'monthly_submission', 'reading_workspaces', 'weekly_reading'):
            with self.subTest(module=name):
                importlib.import_module('learner_api.' + name)
        from django.apps import apps
        self.assertTrue(apps.is_installed('studio_community'))

    def test_timer_uses_owned_evidence_but_manual_and_legacy_values_are_preserved(self):
        data = dict(source='signed_session_owned_visible_page', claimedSeconds=90, verifiedSeconds=30)
        self.assertEqual(time_tracking.selected_duration(data, 'timer'), 30)
        self.assertEqual(time_tracking.selected_duration(data, 'input'), 90)
        self.assertEqual(time_tracking.selected_duration(dict(data, source='signed_session_visible_page'), 'timer'), 90)

    def test_guidance_never_queries_components_outside_main_assignment(self):
        from learner_api import studio_guidance
        with patch.object(studio_guidance.canonical_learning, 'require_profile', return_value={'id': 1, 'learner_type': 'commercial'}), \
             patch.object(studio_scope, 'assigned_component_ids', return_value=['OWNED']) as assigned, \
             patch.object(studio_guidance.canonical_learning, 'query', return_value=[]) as query:
            with self.assertRaises(ServiceError):
                studio_guidance.read_guidance('commercial', 42, 'M', 'W', ['FOREIGN'])
        assigned.assert_not_called()  # Ownership is enforced in the normalized SQL.
        self.assertEqual(query.call_args.args[1], [1, ['FOREIGN'], ['FOREIGN'], 'M', 'W'])
        self.assertIn('learner_training_plan_components', query.call_args.args[0])
        self.assertIn('c.id=ANY(%s)', query.call_args.args[0])

    @override_settings(MIGRATION_MODULES={})
    def test_studio_migration_dependencies_exist_on_main(self):
        # Inspect the real graph without a connection, independently of the
        # runner's disabled-migration configuration for synthetic databases.
        from django.db.migrations.loader import MigrationLoader
        loader = MigrationLoader(None)
        loader.graph.validate_consistency()
        self.assertIn(('studio_knowledge_index', '0001_initial'), loader.graph.nodes)
        self.assertTrue(any(app == 'studio_community' for app, _ in loader.graph.nodes))
        self.assertEqual(loader.detect_conflicts(), {})
        self.assertIn(('learner_api', '0030_studio_reading_workspaces'), loader.graph.nodes)

    def test_notebook_migration_refuses_wrong_database_without_connecting(self):
        from unittest.mock import Mock
        migration = importlib.import_module('learner_api.migrations.0030_studio_reading_workspaces')
        for alias, vendor in (('enrolment', 'postgresql'), ('default', 'sqlite')):
            connection = SimpleNamespace(alias=alias, vendor=vendor, cursor=Mock())
            with self.assertRaises(RuntimeError):
                migration.install(None, SimpleNamespace(connection=connection))
            connection.cursor.assert_not_called()

    def test_studio_runtime_imports_resolve_against_main(self):
        import ast
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        paths = list((root / 'learner_api/studio_ai').rglob('*.py'))
        paths += [root / 'learner_api' / (name + '.py') for name in (
            'monthly_submission', 'owned_timing', 'reading_document_identity', 'reading_workspaces',
            'risk_studio', 'studio_guidance', 'studio_points', 'studio_quiz', 'studio_scope',
            'timing_ownership', 'weekly_certificate', 'weekly_poster', 'weekly_presentation', 'weekly_reading')]
        for path in paths:
            if path.name.startswith(('test', 'check_')) or 'migrations' in path.parts:
                continue
            module = '.'.join(path.relative_to(root).with_suffix('').parts)
            package = module if path.name == '__init__.py' else module.rsplit('.', 1)[0]
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
                if not isinstance(node, ast.ImportFrom):
                    continue
                name = importlib.util.resolve_name('.' * node.level + (node.module or ''), package) if node.level else node.module
                if not name or not name.startswith(('learner_api', 'coach_api', 'curriculum_api', 'studio_', 'login', 'quiz_api')):
                    continue
                with self.subTest(file=path.name, dependency=name):
                    dependency = importlib.import_module(name)
                    for item in node.names:
                        if item.name == '*' or hasattr(dependency, item.name):
                            continue
                        importlib.import_module(name + '.' + item.name)
