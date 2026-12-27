"""Offline EMF regressions. Only local, connected sockets; no AWS client or database."""
from contextlib import redirect_stdout
from io import StringIO
import json
import multiprocessing
import os
import runpy
import socket
import sys
from threading import Event
import unittest
from unittest.mock import Mock, patch

from config import load_metric as metric


def _send_sample(writer, stamp, value):
    metric.install_sender(writer)
    metric._submit('day-api', stamp, value)


def _loopback_pair(*args):
    # Windows implements socketpair only for streams. Exercise real message
    # boundaries with a loopback-only pair in tests. Production has no TCP/UDP port.
    reader = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    writer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for sock in (reader, writer):
        sock.bind(('127.0.0.1', 0))
    reader.connect(writer.getsockname())
    writer.connect(reader.getsockname())
    return reader, writer


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, LOAD_METRIC_SERVICE='day-api', LMS_BATCH_LOAD_METRICS='true'))
        self.enterContext(patch.object(metric, '_sender', None))
        if sys.platform == 'win32':
            self.enterContext(patch.object(socket, 'AF_UNIX', 1, create=True))
            self.enterContext(patch.object(socket, 'socketpair', _loopback_pair))
        self.lines = self.enterContext(redirect_stdout(StringIO()))

    def samples(self):
        return [json.loads(line) for line in self.lines.getvalue().splitlines()]

    def test_idle_and_active_workers_keep_the_same_samples_and_dimensions(self):
        expected = [0, 0, 0, 0, 0, 0, 0.125, 1.75]
        with metric.task_collector() as writer:
            self.assertIsNotNone(writer)
            for number in expected:
                _send_sample(writer, 10000, number)
            _send_sample(writer, 20000, 0)
        first, second = self.samples()
        self.assertEqual(first[metric.METRIC], expected)
        self.assertEqual(second[metric.METRIC], 0)
        self.assertEqual(first['Service'], 'day-api')
        self.assertEqual(first['_aws']['Timestamp'], 10000)
        self.assertEqual(second['_aws']['Timestamp'], 20000)
        schema, = first['_aws']['CloudWatchMetrics']
        self.assertEqual(schema['Namespace'], 'LMS/App')
        self.assertEqual(schema['Dimensions'], [['Service']])
        self.assertEqual(schema['Metrics'][0]['StorageResolution'], 1)

    def test_spawned_worker_passes_a_real_sample_to_its_parent(self):
        with metric.task_collector() as writer:
            self.assertIsNotNone(writer)
            child = multiprocessing.get_context('spawn').Process(target=_send_sample, args=(writer, 10000, 2.25))
            child.start()
            child.join(10)
            if child.is_alive():
                child.terminate()
                child.join(3)
                self.fail('reporter did not return')
            self.assertEqual(child.exitcode, 0)
        self.assertEqual(self.samples()[0][metric.METRIC], 2.25)

    def test_single_reporter_flushes_even_without_a_second_message(self):
        sent = Event()
        with patch.object(metric, '_emit', side_effect=lambda *args: sent.set()), metric.task_collector() as writer:
            _send_sample(writer, 10000, 0)
            self.assertTrue(sent.wait(2))

    def test_maximum_array_length_and_separate_windows(self):
        reader = Mock()
        reader.recv.side_effect = [metric._SAMPLE.pack(10000, 0)] * 101 + [b'']
        metric._collect('day-api', reader, Event())
        first, last = self.samples()
        self.assertEqual(len(first[metric.METRIC]), 100)
        self.assertEqual(last[metric.METRIC], 0)

    def test_congested_or_unavailable_collector_falls_back_to_single_value(self):
        for error in (BlockingIOError(), BrokenPipeError()):
            writer = Mock()
            writer.send.side_effect = error
            _send_sample(writer, 10000, 3)
            writer.setblocking.assert_called_once_with(False)
        self.assertEqual([item[metric.METRIC] for item in self.samples()], [3, 3])
        with patch.object(socket, 'socketpair', side_effect=OSError()), self.assertLogs(level='WARNING'):
            with metric.task_collector() as writer:
                self.assertIsNone(writer)

    def test_disabled_preserves_individual_reports(self):
        with patch.dict(os.environ, LMS_BATCH_LOAD_METRICS='false'), metric.task_collector() as writer:
            self.assertIsNone(writer)
            _send_sample(writer, 10000, 0)
        self.assertEqual(self.samples()[0][metric.METRIC], 0)

    def test_launcher_binds_the_collector_before_worker_start_with_a_server_double(self):
        # This checks only the launcher's wiring. The Linux suite exercises fcntl and Uvicorn.
        server = Mock()
        sent = []
        class Supervisor:
            def __init__(self, config, target, sockets):
                self.target, self.sockets = target, sockets

            def run(self):
                self.target(sockets=self.sockets)

        def run_app(sockets):
            self.assertIsNotNone(metric._sender)
            sent.append(sockets)
            metric._submit('day-api', 10000, 0.75)

        server.Server.return_value.run.side_effect = run_app
        modules = {'fcntl': Mock(), 'uvicorn': server,
                   'uvicorn.supervisors': Mock(Multiprocess=Supervisor),
                   'uvicorn.supervisors.multiprocess': Mock()}
        with patch.dict(sys.modules, modules), patch.dict(os.environ, WEB_CONCURRENCY='8', WORKER_MAX_MEMORY_MB='0'):
            # The Linux startup suite may already have loaded real Uvicorn.
            # Use a fresh launcher here. patch.dict restores the original module.
            sys.modules.pop('config.serve', None)
            launcher = runpy.run_module('config.serve', run_name='test_launcher')
            launcher['main']('synthetic:app')
        self.assertEqual(sent, [[server.Config.return_value.bind_socket.return_value]])
        self.assertEqual(self.samples()[0][metric.METRIC], 0.75)

    def test_aligned_sample_uses_actual_elapsed_time(self):
        writer = Mock()
        metric.install_sender(writer)
        load = Mock()
        load.take.return_value = 0.125
        with patch.object(metric.time, 'monotonic', side_effect=[10, 17]), patch.object(
                metric.time, 'time', side_effect=[3, 10, 10]), patch.object(
                metric.time, 'sleep', side_effect=[None, StopIteration]) as sleep:
            with self.assertRaises(StopIteration):
                metric._report('day-api', load)
        self.assertEqual(sleep.call_args_list[0].args, (7,))
        load.take.assert_called_once_with(7)
        self.assertEqual(metric._SAMPLE.unpack(writer.send.call_args.args[0]), (10000, 0.125))
