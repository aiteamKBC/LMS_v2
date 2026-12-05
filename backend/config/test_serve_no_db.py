"""config/serve.py: worker memory limit and one-restart-at-a-time lock."""

import io
import json
import os
import tempfile
import time
from unittest import TestCase, mock

from config import serve


class WorkerMemoryLimitTests(TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ('WORKER_MAX_MEMORY_MB', 'ECS_CONTAINER_METADATA_URI_V4'):
            os.environ.pop(name, None)

    def test_one_worker_never_restarts(self):
        os.environ['WORKER_MAX_MEMORY_MB'] = '1024'
        self.assertEqual(serve.worker_memory_limit_mb(1), 0)

    def test_explicit_limit(self):
        os.environ['WORKER_MAX_MEMORY_MB'] = '900'
        self.assertEqual(serve.worker_memory_limit_mb(8), 900)

    def test_zero_turns_restarts_off(self):
        os.environ['WORKER_MAX_MEMORY_MB'] = '0'
        self.assertEqual(serve.worker_memory_limit_mb(8), 0)

    def test_bad_value_turns_restarts_off(self):
        os.environ['WORKER_MAX_MEMORY_MB'] = 'lots'
        self.assertEqual(serve.worker_memory_limit_mb(8), 0)

    def test_too_small_turns_restarts_off(self):
        os.environ['WORKER_MAX_MEMORY_MB'] = '100'
        self.assertEqual(serve.worker_memory_limit_mb(8), 0)

    def test_outside_ecs_without_setting_is_off(self):
        self.assertEqual(serve.worker_memory_limit_mb(8), 0)

    def test_default_is_80_percent_of_task_memory_per_worker(self):
        os.environ['ECS_CONTAINER_METADATA_URI_V4'] = 'http://169.254.170.2/v4/abc'
        body = io.BytesIO(json.dumps({'Limits': {'CPU': 2, 'Memory': 10240}}).encode())
        with mock.patch.object(serve.urllib.request, 'urlopen', return_value=body) as urlopen:
            self.assertEqual(serve.worker_memory_limit_mb(8), 1024)  # day-api: 10 GB, 8 workers
        self.assertEqual(urlopen.call_args.args[0], 'http://169.254.170.2/v4/abc/task')

    def test_unreadable_metadata_is_off(self):
        os.environ['ECS_CONTAINER_METADATA_URI_V4'] = 'http://169.254.170.2/v4/abc'
        with mock.patch.object(serve.urllib.request, 'urlopen', side_effect=OSError('down')):
            self.assertEqual(serve.worker_memory_limit_mb(8), 0)


class RecycleLockTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, 'recycle.lock')

    def test_first_claim_wins_and_records_time(self):
        self.assertTrue(serve.claim_recycle_turn(self.path, 60, now=1000.0))
        with open(self.path) as lock_file:
            self.assertEqual(float(lock_file.read()), 1000.0)

    def test_second_worker_waits_while_first_holds_lock(self):
        self.assertTrue(serve.claim_recycle_turn(self.path, 0, now=1000.0))
        # flock is per open file description, so a second open in this
        # process stands in for another worker
        self.assertFalse(serve.claim_recycle_turn(self.path, 0, now=2000.0))

    def test_cooldown_after_last_restart(self):
        with open(self.path, 'w') as lock_file:
            lock_file.write('1000.000')
        self.assertFalse(serve.claim_recycle_turn(self.path, 60, now=1030.0))
        self.assertTrue(serve.claim_recycle_turn(self.path, 60, now=1061.0))


class RssTests(TestCase):
    def test_reads_own_memory(self):
        rss = serve.rss_mb()
        self.assertIsNotNone(rss)
        self.assertGreater(rss, 1)


class HealthHoldTests(TestCase):
    """config/health.py: /health/ answers 503 while a new task starts up."""

    def _call(self, app):
        import asyncio

        sent = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {'type': 'http.request'}

        asyncio.run(app({'type': 'http', 'path': '/health/'}, receive, send))
        return sent[0]['status'], sent[1]['body']

    def _app(self, **env):
        from config import health

        async def inner(scope, receive, send):  # never reached for /health/
            raise AssertionError('health check reached the app')

        with mock.patch.dict(os.environ, env, clear=False):
            for name in ('HEALTH_READY_AFTER_SECONDS', 'LMS_SERVER_STARTED_AT'):
                if name not in env:
                    os.environ.pop(name, None)
            return health.with_health_check(inner)

    def test_off_by_default(self):
        self.assertEqual(self._call(self._app()), (200, b'ok'))

    def test_holds_traffic_while_starting(self):
        app = self._app(HEALTH_READY_AFTER_SECONDS='150', LMS_SERVER_STARTED_AT=str(time.time()))
        self.assertEqual(self._call(app), (503, b'starting'))

    def test_ready_after_hold(self):
        app = self._app(HEALTH_READY_AFTER_SECONDS='150', LMS_SERVER_STARTED_AT=str(time.time() - 151))
        self.assertEqual(self._call(app), (200, b'ok'))

    def test_hold_counts_from_container_start_not_worker_start(self):
        from config import health

        env = {'HEALTH_READY_AFTER_SECONDS': '150', 'LMS_SERVER_STARTED_AT': '1000'}
        self.assertEqual(health.ready_at(env, now=5000), 1150)
        self.assertEqual(health.ready_at({'HEALTH_READY_AFTER_SECONDS': '150'}, now=5000), 5150)
        self.assertEqual(health.ready_at({}, now=5000), 0)

    def test_main_records_server_start(self):
        with mock.patch.dict(os.environ, {'WEB_CONCURRENCY': '1'}, clear=False), \
                mock.patch.object(serve.uvicorn, 'run') as run:
            os.environ.pop('LMS_SERVER_STARTED_AT', None)
            serve.main(app='x:y')
            self.assertAlmostEqual(float(os.environ['LMS_SERVER_STARTED_AT']), time.time(), delta=5)
        self.assertEqual(run.call_args.kwargs['workers'], 1)


class CurriculumWarmDetectionTests(TestCase):
    """curriculum_api/apps.py must still see config.serve workers as a web server."""

    def test_serve_launcher_counts_as_web_server(self):
        from curriculum_api.apps import serves_curriculum_pages

        env = {'LOAD_METRIC_SERVICE': 'night-api'}
        self.assertTrue(serves_curriculum_pages(['/app/config/serve.py'], env))
        self.assertTrue(serves_curriculum_pages(['/usr/local/bin/uvicorn', 'config.asgi:application'], env))
        self.assertFalse(serves_curriculum_pages(['/app/config/serve.py'], {'LOAD_METRIC_SERVICE': 'day-api'}))
        self.assertFalse(serves_curriculum_pages(['manage.py', 'process_session_results'], env))


class PatientSupervisorTests(TestCase):
    """New workers get a start-up grace period before the liveness ping."""

    class FakeProcess:
        def __init__(self, alive=True, answers=True):
            self.process = mock.Mock()
            self.process.is_alive.return_value = alive
            self.answers = answers
            self.pings = []
            self.pid = 123
            self.killed = False

        def ping(self, timeout):
            self.pings.append(timeout)
            return self.answers

        def kill(self):
            self.killed = True

        def join(self):
            pass

    def _supervisor(self, processes, grace=180, timeout=30):
        sup = serve.PatientMultiprocess.__new__(serve.PatientMultiprocess)  # no signal handlers in tests
        sup.processes = list(processes)
        sup.boot_grace_seconds = grace
        sup.ping_timeout_seconds = timeout
        sup.should_exit = mock.Mock(is_set=mock.Mock(return_value=False))
        sup.config = sup.target = sup.sockets = None
        return sup

    def test_starting_worker_is_not_pinged(self):
        sup = self._supervisor([])
        busy = self.FakeProcess(answers=False)
        self.assertTrue(sup._healthy(busy, now=1000))
        self.assertTrue(sup._healthy(busy, now=1179))
        self.assertEqual(busy.pings, [])

    def test_after_grace_a_hung_worker_is_found_with_the_long_timeout(self):
        sup = self._supervisor([])
        hung = self.FakeProcess(answers=False)
        sup._healthy(hung, now=1000)
        self.assertFalse(sup._healthy(hung, now=1181))
        self.assertEqual(hung.pings, [30])

    def test_exited_worker_is_replaced_at_once(self):
        sup = self._supervisor([])
        gone = self.FakeProcess(alive=False)
        self.assertFalse(sup._healthy(gone, now=1000))

    def test_keep_alive_replaces_only_unhealthy_workers(self):
        ok, gone = self.FakeProcess(), self.FakeProcess(alive=False)
        sup = self._supervisor([ok, gone])
        with mock.patch.object(serve, 'Process') as new_process:
            sup.keep_subprocess_alive()
        self.assertFalse(ok.killed)
        self.assertTrue(gone.killed)
        new_process.return_value.start.assert_called_once()
        self.assertIs(sup.processes[1], new_process.return_value)
        self.assertIs(sup.processes[0], ok)
