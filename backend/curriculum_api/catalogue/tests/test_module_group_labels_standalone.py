"""Database-free regression: stale catalogue payload versus current FK placement."""
import copy
import ast
from contextlib import nullcontext
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from curriculum_api.catalogue.api.module_reads import curriculum_modules
from curriculum_api.catalogue.application.module_group_labels import refresh_module_groups
from curriculum_api.catalogue.infrastructure.module_group_reads import read_module_groups


class ModuleGroupLabelsTests(unittest.TestCase):
    def setUp(self):
        self.cached = [{'moduleCatalogueId': 'MOD-ONE', 'name': 'Scheduling',
                        'groupId': 'GROUP-OLD', 'group': '', 'weeks': 16,
                        'deliveryMetadata': {'groupId': 'GROUP-OLD', 'group': '', 'tutor': 'Keep'}}]
        self.row = {'module_catalogue_id': 'MOD-ONE', 'group_id': 'GROUP-ONE', 'group_name': 'G1-W'}
        self.read = Mock(side_effect=lambda ids: [dict(self.row)])

    def response(self, compact=True, group='GROUP-ONE'):
        return curriculum_modules(
            SimpleNamespace(GET={'compact': '1' if compact else '', 'group_id': group}),
            CURRICULUM_SCHEMA='curriculum',
            build_curriculum_payload=Mock(side_effect=AssertionError('Unexpected rebuild')),
            build_curriculum_payload_from_rows=Mock(side_effect=AssertionError('Unexpected rebuild')),
            cached_curriculum_value=lambda key, factory, **kw: (
                {'modules': self.cached} if key.startswith('overview:') else self.cached),
            clean_str=lambda value: str(value or '').strip(), compact_module_list_rows=lambda rows: rows,
            curriculum_collection_response=lambda payload, key, rows, **kw: rows,
            curriculum_read_scope=nullcontext, curriculum_visibility=lambda request: 'operational',
            enrich_modules_with_authoring=Mock(side_effect=AssertionError('Unexpected rebuild')),
            get_cached_curriculum_rows=Mock(side_effect=AssertionError('Unexpected rebuild')),
            is_archived_module_summary=lambda row: False, normalise=lambda value: str(value or '').lower(),
            programme_deleted_row=lambda row: False, request_bypasses_curriculum_cache=lambda request: False,
            read_module_groups=self.read,
        )

    def test_cache_hit_resolves_current_group_before_filtering_compact_and_full(self):
        original = copy.deepcopy(self.cached)
        for compact in (True, False):
            with self.subTest(compact=compact):
                result = self.response(compact)
                self.assertEqual(len(result), 1)
                self.assertEqual((result[0]['groupId'], result[0]['group']), ('GROUP-ONE', 'G1-W'))
                self.assertEqual(result[0]['deliveryMetadata'], {
                    'groupId': 'GROUP-ONE', 'group': 'G1-W', 'tutor': 'Keep'})
                self.assertEqual(result[0]['weeks'], 16)
                self.assertEqual(self.response(compact, group='GROUP-OLD'), [])
        self.assertEqual(self.cached, original)
        self.read.assert_called_with(['MOD-ONE'])

    def test_tutor_comes_from_the_current_fk_and_never_from_the_cached_name(self):
        self.cached[0]['tutor'] = 'Old Name'
        self.row.update({'tutor_id': 'TUTOR-7', 'tutor_name': 'Current Name'})
        result = self.response()[0]
        self.assertEqual((result['tutorId'], result['tutor']), ('TUTOR-7', 'Current Name'))
        self.row.update({'tutor_id': None, 'tutor_name': None})
        result = self.response()[0]
        self.assertEqual((result['tutorId'], result['tutor']), ('', ''))
        self.assertEqual(self.cached[0]['tutor'], 'Old Name')

    def test_rename_and_reassignment_do_not_require_content_cache_invalidation(self):
        self.assertEqual(self.response()[0]['group'], 'G1-W')
        self.row['group_name'] = 'Renamed group'
        self.assertEqual(self.response()[0]['group'], 'Renamed group')
        self.row.update(group_id='GROUP-TWO', group_name='G2')
        self.assertEqual(self.response(), [])
        self.assertEqual(self.response(group='GROUP-TWO')[0]['group'], 'G2')

    def test_cleared_or_missing_group_has_no_stale_name_fallback(self):
        for group_id in (None, 'GROUP-MISSING'):
            self.row.update(group_id=group_id, group_name='')
            result = refresh_module_groups(self.cached, read_module_groups=self.read)
            self.assertEqual(result[0]['group'], '')
            self.assertEqual(result[0]['groupId'], group_id or '')

    def test_identity_not_title_and_free_course_contract_preserved(self):
        other = {'moduleCatalogueId': 'MOD-OTHER', 'name': 'Scheduling', 'group': 'Other'}
        free = {**self.cached[0], 'isFreeCourse': True, 'groupId': '', 'group': ''}
        result = refresh_module_groups([*self.cached, other, free], read_module_groups=self.read)
        self.assertEqual(result[0]['group'], 'G1-W')
        self.assertIs(result[1], other)
        self.assertIs(result[2], free)

    def test_shared_content_does_not_replace_another_deliverys_group(self):
        other = {**self.cached[0], 'deliveryModuleId': 'MOD-OTHER', 'groupId': 'GROUP-TWO', 'group': 'G2'}
        self.read.side_effect = lambda ids: [self.row, {
            'module_catalogue_id': 'MOD-OTHER', 'group_id': 'GROUP-TWO', 'group_name': 'G2',
        }]
        result = refresh_module_groups([*self.cached, other], read_module_groups=self.read)
        self.assertEqual([row['group'] for row in result], ['G1-W', 'G2'])

    def test_failed_placement_read_is_not_silently_returned_as_stale_success(self):
        self.read.side_effect = RuntimeError('read unavailable')
        with self.assertRaisesRegex(RuntimeError, 'read unavailable'):
            self.response()

    def test_canonical_sql_resolves_by_group_id_after_rename_and_reassignment(self):
        # Execute the actual pure SQL projection on an isolated in-memory DB.
        # Loading only the SQL function avoids Django settings/startup entirely.
        path = Path(__file__).resolve().parents[1] / 'infrastructure' / 'authoring_sql.py'
        tree = ast.parse(path.read_text(encoding='utf-8'))
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                        and node.name == 'derived_placement_names_sql')
        mapping = next(node for node in tree.body if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id == 'PLACEMENT_NAME_DERIVED_COLUMNS'
                               for target in node.targets))
        env = {'derived_programme_name_sql': lambda table: ''}
        exec(compile(ast.Module(body=[mapping, function], type_ignores=[]), str(path), 'exec'), env)
        sql = env['derived_placement_names_sql'](
            'modules', authoring_table_name=lambda table: f'curriculum.{table}',
            has_column=lambda table, column: column == 'group_id',
        )['group_name']
        with sqlite3.connect(':memory:') as db:
            db.create_function('btrim', 1, lambda value: value.strip())
            db.execute("attach database ':memory:' as curriculum")
            db.execute('create table curriculum.groups(group_id text primary key, group_name text)')
            db.execute('create table curriculum.modules(module_catalogue_id text primary key, group_id text)')
            db.executemany('insert into curriculum.groups values (?, ?)', [('G1', 'G1-W'), ('G2', 'G1-W')])
            db.execute("insert into curriculum.modules values ('MOD-ONE', 'G1')")
            def read():
                return db.execute(f'select group_id, {sql} from curriculum.modules').fetchone()
            self.assertEqual(read(), ('G1', 'G1-W'))
            db.execute("update curriculum.groups set group_name='Renamed' where group_id='G1'")
            self.assertEqual(read(), ('G1', 'Renamed'))
            db.execute("update curriculum.modules set group_id='G2'")
            self.assertEqual(read(), ('G2', 'G1-W'))
            db.execute("update curriculum.modules set group_id='missing'")
            self.assertEqual(read(), ('missing', ''))

    def test_reader_uses_existing_canonical_projection_without_schema_writes(self):
        fetch = Mock(return_value=[self.row])
        dependencies = {
            'curriculum_api.catalogue.infrastructure.authoring_runtime': SimpleNamespace(authoring_fetch_all=fetch),
            'curriculum_api.catalogue.infrastructure.database_reads': SimpleNamespace(
                AUTHORING_MODULES_TABLE='modules',
                curriculum_in_clause=lambda column, ids: (f'{column} in (%s)', ids)),
        }
        with patch.dict(sys.modules, dependencies):
            self.assertEqual(read_module_groups(['MOD-ONE']), [self.row])
        fetch.assert_called_once_with(
            'modules', 'module_catalogue_id in (%s)', ['MOD-ONE'], ensure_tables=False,
            columns=('module_catalogue_id', 'group_id', 'group_name', 'tutor_id', 'tutor_name'),
        )


if __name__ == '__main__':
    unittest.main()
