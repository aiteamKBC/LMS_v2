"""Isolated canonical batching and closed-month protection regression cases."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from old_otjh import repository
from learner_api import attendance_otjh, studio_read_context


class StudioCanonicalBatchTests(TestCase):
    def setUp(self):
        self.connections = {'enrolment': SimpleNamespace(vendor='postgresql'),
                            'audit': SimpleNamespace(vendor='postgresql')}
        self.enterContext(patch.object(repository, 'connections', self.connections))
        self.enterContext(patch('curriculum_api.learning_storage.read_sql', side_effect=lambda sql, conn: sql))
        self.batch = self.enterContext(patch.object(studio_read_context, 'read_batch',
            return_value=[[{'value': None, 'metadata': '{"saved":true}'}]]))

    def test_batch_reuses_exact_query_keys_and_copies_results(self):
        statement = ('SELECT value,metadata WHERE learner_id=%s', [7])
        with studio_read_context.studio_read_scope(), repository.request_read_scope():
            result = repository.studio_query_batch([statement, statement])
            self.assertEqual(result, [[{'value': None, 'metadata': {'saved': True}}]] * 2)
            result[0][0]['metadata']['saved'] = False
            self.assertEqual(repository.query(*statement), [{'value': None, 'metadata': {'saved': True}}])
            self.assertEqual(self.batch.call_args.args[1], [statement])
            self.batch.assert_called_once()

    def test_alias_and_learner_cannot_share_results(self):
        with studio_read_context.studio_read_scope(), repository.request_read_scope():
            repository.studio_query_batch([('SELECT value WHERE learner_id=%s', [7])])
            repository.studio_query_batch([('SELECT value WHERE learner_id=%s', [8])])
            token = repository._query_alias.set('audit')
            try:
                repository.studio_query_batch([('SELECT value WHERE learner_id=%s', [7])])
            finally:
                repository._query_alias.reset(token)
            self.assertEqual(self.batch.call_count, 3)
            self.assertIs(self.batch.call_args.args[0], self.connections['audit'])

    def test_failure_has_no_partial_cache_or_sequential_retry(self):
        self.batch.side_effect = RuntimeError('batch unavailable')
        with studio_read_context.studio_read_scope(), repository.request_read_scope():
            with self.assertRaisesRegex(RuntimeError, 'batch unavailable'):
                repository.studio_query_batch([('SELECT value', [])])
            self.assertEqual(repository._read_scope.get()[0], {})
            self.batch.assert_called_once()

    def test_tab_and_custom_reads_keep_existing_path(self):
        with patch.object(repository, 'query', return_value=[{'value': 1}]) as query:
            self.assertEqual(repository.studio_query_batch([('SELECT value', [])]), [[{'value': 1}]])
            query.assert_called_once_with('SELECT value', [])
            self.batch.assert_not_called()

    def test_write_or_lock_is_not_pipelined(self):
        with studio_read_context.studio_read_scope(), repository.request_read_scope():
            for sql in ('DELETE FROM evidence', 'SELECT value FOR UPDATE', 'SELECT nextval(%s)'):
                with self.assertRaises(ValueError):
                    repository.studio_query_batch([(sql, [])])
            self.batch.assert_not_called()

    def test_protected_months_batch_keeps_first_capture_and_all_lock_sources(self):
        signatures = [
            {'learner_id': 7, 'report_month': '2026-10', 'signature_data': {'rows': [{'actual_hours': 2}]}},
            {'learner_id': 7, 'report_month': '2026-10', 'signature_data': {'rows': [{'actual_hours': 9}]}},
            {'learner_id': 8, 'report_month': '2026-11', 'signature_data': None},
        ]
        locks = [{'learner_id': 7, 'report_month': '2026-10'}, {'learner_id': 7, 'report_month': '2026-12'}]
        normal = Mock(side_effect=deepcopy([signatures, locks]))
        expected = attendance_otjh.protected_months([7, 8, 7], normal)
        with studio_read_context.studio_read_scope(), repository.request_read_scope():
            self.batch.return_value = deepcopy([signatures, locks])
            actual = attendance_otjh.protected_months([7, 8, 7], repository.query)
        self.assertEqual(actual, expected)
        statements = self.batch.call_args.args[1]
        self.assertEqual(statements, [(call.args[0], call.args[1]) for call in normal.call_args_list])
        self.assertEqual(actual[7]['2026-10']['rows'][0]['actual_hours'], 2)

    def test_alternate_table_mapping_is_preserved_without_batching(self):
        read = Mock(side_effect=[[], []])
        with studio_read_context.studio_read_scope():
            self.assertEqual(attendance_otjh.protected_months([7], read,
                table=lambda name, schema='Learner': 'synthetic.' + name), {})
        self.assertTrue(all('"Learner".' not in call.args[0] for call in read.call_args_list))
        self.batch.assert_not_called()
