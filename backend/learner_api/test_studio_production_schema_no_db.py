"""Production-schema regressions using synthetic data, no application database."""
from copy import deepcopy
import importlib
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from learner_api.module_placement_sql import current_module_sql
from learner_api import studio_scope, weekly_presentation
from learner_api.studio_ai import sources
from learner_api.studio_ai.knowledge.catalog import Catalog
from learner_api.studio_ai.knowledge.search import authorized_cte


class ProductionSchemaTests(TestCase):
    def test_module_visibility_uses_canonical_status_without_removed_deletion_columns(self):
        # This is an explicitly in-memory SQL fixture, not a Django connection.
        # Preserve dev's normalized schema and its explicit inactive-only rule.
        with sqlite3.connect(':memory:') as db:
            db.create_function('btrim', 1, lambda value: value.strip())
            db.execute('CREATE TABLE modules(id text, status text)')
            db.executemany('INSERT INTO modules VALUES(?,?)', [
                ('live', 'active'), ('unset', None), ('legacy', 'unknown'),
                ('hidden', 'inactive'), ('hidden-spaces', ' Inactive '),
            ])
            actual = db.execute('SELECT id FROM modules m WHERE ' + current_module_sql()).fetchall()
        self.assertEqual(actual, [('live',), ('unset',), ('legacy',)])

    def assert_production_visibility(self, sql, *, assignment_check=False):
        self.assertIn(current_module_sql('m'), sql)
        self.assertIn(visible_week_sql('w'), sql)
        self.assertIn(visible_child_sql('c'), sql)
        for alias in ('m', 'w', 'c'):
            self.assertIn(alias + '.status', sql)
            self.assertNotIn(alias + '.deleted_at', sql)
        if not assignment_check:
            self.assertNotIn('learner_training_plan_', sql)

    def test_home_metadata_preserves_progress_hours_grades_and_ksbs(self):
        activity = dict(id='C1', status='completed', actualHours=1.25,
            expectedHours=2, grade=88, passed=True, ksbCodes=['K1'],
            recordedKsbCodes=['K2'], reflectionKsbs=[{'status': 'accepted', 'codes': ['S1']}])
        payload = {'selectedWeek': {'weekId': 'slot:M1:1', 'activities': [deepcopy(activity)],
            'summary': {'otjhHours': 1.25, 'achievedKsbCount': 1}}}
        before = deepcopy(payload)
        metadata = [{'id': 'C1', 'title': 'Synthetic reading', 'type': 'reading',
            'module_catalogue_id': 'M1', 'week_id': 'W1',
            'presentation': {'pointNumber': 1, 'source_content_type': 'point_reading'}}]
        with patch.object(weekly_presentation.canonical_learning, 'query',
                side_effect=[metadata, [{'summary': 'Introduction', 'learning_outcomes': ['Outcome']}]]) as query:
            studio_scope.add_week_presentation(payload, {'moduleId': 'M1', 'weekId': 'W1'})
        self.assert_production_visibility(query.call_args_list[0].args[0])
        self.assertEqual(query.call_args_list[0].args[1], ['M1', 'W1', ['C1']])
        actual = payload['selectedWeek']['activities'][0]
        self.assertEqual({key: actual[key] for key in activity}, activity)
        self.assertEqual(payload['selectedWeek']['summary'], before['selectedWeek']['summary'])
        self.assertEqual(actual['pointNumber'], 1)
        self.assertEqual(payload['selectedWeek']['learningOutcomes'], ['Outcome'])

    def test_ai_content_rechecks_production_assignment_before_reading(self):
        context = {'moduleId': 'M1', '_physicalWeekId': 'W1'}
        with patch.object(studio_scope, 'assigned_component_ids', return_value=['OWNED']) as assigned, \
             patch('learner_api.canonical_learning.require_profile', return_value={'id': 7, 'learner_type': 'commercial'}), \
             patch('learner_api.canonical_learning.query', return_value=[]) as query:
            account = SimpleNamespace(role='learner', subject_id=42)
            self.assertEqual(sources.read_rows(account, 'commercial', 42, context, ['OWNED', 'FOREIGN']), [])
        assigned.assert_not_called()
        self.assert_production_visibility(query.call_args.args[0], assignment_check=True)
        self.assertIn('learner_training_plan_components', query.call_args.args[0])
        self.assertEqual(query.call_args.args[1][:4], [7, 'M1', 'W1', ['OWNED', 'FOREIGN']])
        self.assertCountEqual(query.call_args.args[1][4], ['powerpoint', 'reading', 'audio', 'podcast', 'video'])

    def test_knowledge_catalog_and_authorization_use_production_archive_rules(self):
        store = Mock()
        store.rows.return_value = []
        catalog = Catalog(store)
        catalog.components('M1', 'W1', 'C1')
        self.assert_production_visibility(store.rows.call_args.args[0])
        catalog.weeks('M1', 'W1')
        sql = store.rows.call_args.args[0]
        self.assertIn(current_module_sql('m'), sql)
        self.assertIn(visible_week_sql('w'), sql)
        self.assertIn('w.status', sql)
        sql = authorized_cte()
        self.assert_production_visibility(sql, assignment_check=True)
        self.assertIn(visible_child_sql('member_source'), sql)
        self.assertIn('s.component_id=ANY(%s)', sql)
        self.assertIn('s.member_component_ids<@%s::text[]', sql)

    def test_unapplied_knowledge_migration_accepts_production_columns_with_required_keys(self):
        migration = importlib.import_module('studio_knowledge_index.migrations.0001_initial')
        columns = {
            'modules': ('module_catalogue_id', 'status'),
            'weeks': ('id', 'module_catalogue_id', 'title', 'summary', 'learning_outcomes', 'status'),
            'components': ('id', 'module_catalogue_id', 'week_id', 'type', 'title', 'description', 'settings_json', 'status'),
            'web_week_points': ('week_id', 'module_id', 'points_json', 'revision'),
        }
        cursor = Mock()
        cursor.fetchone.side_effect = [(None, None), (True, True, True, True)]
        cursor.fetchall.side_effect = [
            [(table, column) for table, names in columns.items() for column in names],
            [('modules', ['module_catalogue_id']), ('weeks', ['id', 'module_catalogue_id']),
             ('components', ['id'])],
        ]
        connection = Mock(alias='default', vendor='postgresql', pg_version=180000)
        connection.cursor.return_value.__enter__ = Mock(return_value=cursor)
        connection.cursor.return_value.__exit__ = Mock(return_value=False)
        migration.preflight(None, SimpleNamespace(connection=connection))
        for call in cursor.execute.call_args_list:
            self.assertTrue(call.args[0].lstrip().startswith('SELECT'))
        for alias in ('m', 'w', 'c'):
            self.assertNotIn(alias + '.deleted_at', migration.SQL)
            self.assertNotIn(alias + '.deleted_via_parent', migration.SQL)
            self.assertIn(alias + '.status', migration.SQL)
