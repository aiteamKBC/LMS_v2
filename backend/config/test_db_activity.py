"""Synthetic executors and log batches. No database, settings files or network."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from django.db.backends.base.base import BaseDatabaseWrapper
from coach_api.management.commands.graph_worker_report import counters
from config import db_activity, observability


class DBActivityTests(unittest.TestCase):
    def setUp(self):
        self.now = self.enterContext(patch.object(db_activity.time, 'time', return_value=1800000000))
        self.emit = self.enterContext(patch.object(observability, 'metric_event'))
        self.probe = db_activity.Activity(1800000300)

    def test_install_only_for_explicit_short_window(self):
        signal = Mock()
        for value in ('', 'wrong', 1800000000, 1800604801):
            with self.assertLogs(db_activity.log, 'WARNING'):
                db_activity.install(value, signal)
        signal.connect.assert_not_called()
        db_activity.install('1800000300', signal)
        signal.connect.assert_called_once()

    def test_early_connect_inside_scoped_query_timer_and_reconnect(self):
        db = SimpleNamespace(vendor='postgresql', execute_wrappers=[])
        timer = Mock()
        with BaseDatabaseWrapper.execute_wrapper(db, timer):
            self.probe.attach(None, db)
            self.probe.attach(None, db)
            self.assertEqual(db.execute_wrappers, [self.probe, timer])
        self.assertEqual(db.execute_wrappers, [self.probe])
        other = SimpleNamespace(vendor='sqlite', execute_wrappers=[])
        self.probe.attach(None, other)
        self.assertEqual(other.execute_wrappers, [])

    def test_only_first_operation_per_source_and_minute_no_parameters(self):
        execute = Mock(return_value=54)
        thread = SimpleNamespace(name='coach-recordings-0')
        args = ('sensitive statement', ['sensitive value'], False, {})
        with patch.object(db_activity.threading, 'current_thread', return_value=thread):
            for _ in range(10):
                self.assertEqual(self.probe(execute,*args),54)
            thread.name = 'feedback-quality-tickets'
            self.probe(execute,*args)
            self.now.return_value += 60
            self.probe(execute,*args)
            self.now.return_value += 241
            self.probe(execute,*args)
        self.assertEqual(execute.call_count,13)
        self.assertEqual([c.kwargs['stage'] for c in self.emit.call_args_list],
                         ['coach_recordings', 'quality', 'quality'])
        self.assertNotIn('sensitive',repr(self.emit.call_args_list))

    def test_metrics_do_not_change_original_error_or_repeat_query(self):
        execute = Mock(side_effect=ValueError('original'))
        self.emit.side_effect = RuntimeError()
        with self.assertLogs(db_activity.log, 'WARNING'), self.assertRaisesRegex(ValueError,'original'):
            self.probe(execute, 'query', (), False, {})
        execute.assert_called_once()
        self.assertFalse(self.probe.until)

    def test_source_allowlist_excludes_user_supplied_names(self):
        with patch.object(db_activity.threading, 'current_thread', return_value=SimpleNamespace(name='unknown')), \
                patch.object(db_activity.sys, 'argv', ['app', 'private-name']):
            self.assertEqual(db_activity.source(), 'other')

    def test_offline_comparison_unions_replicas_and_does_not_invent_coverage(self):
        records = [(130,'coach'),(100,'web'),(115,'session'),(115,'coach'),(100,'web'),(126,['bad'])]
        result = counters(json.dumps(dict(event='db_activity',activity_minute=m,stage=s)) for m,s in records)
        self.assertEqual(result['db_minutes_seen'], 3)
        self.assertEqual(result['db_minutes_coach'], 2)
        self.assertEqual(result['db_solo_minutes_coach'], 1)
        self.assertEqual(result['db_possible_idle_minutes_5m'], 18)
        self.assertEqual(result['invalid_lines'],1)
        self.assertNotIn('db_minutes_seen',counters([]))
