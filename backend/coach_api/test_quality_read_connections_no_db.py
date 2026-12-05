"""Connection reuse and transaction boundaries without a database or network."""
import unittest
from unittest.mock import MagicMock, patch

import psycopg

from . import quality_review_store as store


class QualityReadConnectionTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket', side_effect=AssertionError('Network forbidden')).start()
        patch.object(store, '_read_pool', None).start()
        patch.object(store, '_read_pool_key', None).start()
        self.dsn = patch('coach_api.recordings_saved_evidence.source_dsn', return_value='synthetic-source').start()
        self.factory = patch('psycopg_pool.ConnectionPool').start()
        self.pool = self.factory.return_value
        self.connection = self.pool.connection.return_value.__enter__.return_value

    def test_reuses_bounded_pool_but_opens_a_fresh_read_only_transaction_each_time(self):
        for _ in range(2):
            with store.connect() as connection:
                self.assertIs(connection, self.connection)
                connection.execute('SELECT current_data')
        self.factory.assert_called_once()
        self.pool.open.assert_called_once_with()
        self.assertEqual(self.pool.connection.call_count, 2)
        self.assertEqual(self.connection.transaction.call_count, 2)
        self.assertEqual(self.connection.transaction.return_value.__exit__.call_count, 2)
        statements = [call.args[0] for call in self.connection.execute.call_args_list]
        self.assertEqual(sum(sql.startswith('SET TRANSACTION READ ONLY;') for sql in statements), 2)
        self.assertEqual(statements.count('SELECT current_data'), 2)
        options = self.factory.call_args.kwargs
        self.assertEqual((options['min_size'], options['max_size'], options['timeout']), (0, 4, 10))
        self.assertIsNotNone(options['check'])
        self.assertIsNone(options['kwargs']['prepare_threshold'])

    def test_read_failure_rolls_back_before_returning_the_connection_and_is_sanitized(self):
        self.connection.execute.side_effect = psycopg.OperationalError('synthetic secret detail')
        with self.assertRaises(store.ReviewUnavailable) as failure:
            with store.connect():
                self.fail('Failed transaction must not yield')
        self.assertNotIn('synthetic secret detail', str(failure.exception))
        self.assertIs(self.connection.transaction.return_value.__exit__.call_args.args[0], psycopg.OperationalError)
        self.pool.connection.return_value.__exit__.assert_called_once()

    def test_changed_target_replaces_the_pool_and_fork_reset_does_not_reuse_it(self):
        first, second = MagicMock(), MagicMock()
        self.factory.side_effect = [first, second]
        self.assertIs(store._reader_pool('source-a'), first)
        self.assertIs(store._reader_pool('source-b'), second)
        first.close.assert_called_once()
        store._reset_read_pool()
        self.assertIsNone(store._read_pool)
        self.assertIsNone(store._read_pool_key)

    def test_write_uses_its_existing_dedicated_connection(self):
        with patch('psycopg.connect') as direct:
            with store.connect(write=True) as connection:
                self.assertIs(connection, direct.return_value.__enter__.return_value)
        self.factory.assert_not_called()
        self.assertEqual(direct.call_args.kwargs['options'], '-c default_transaction_read_only=off')

    def test_missing_configuration_fails_without_opening_a_pool(self):
        self.dsn.return_value = ''
        with self.assertRaises(store.ReviewUnavailable):
            with store.connect():
                self.fail('Unconfigured store must not yield')
        self.factory.assert_not_called()
