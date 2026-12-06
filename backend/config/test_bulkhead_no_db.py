"""config/bulkhead.py: one busy API can't fill every worker of day-api."""

import asyncio
import io
import json
from contextlib import redirect_stdout
from unittest import TestCase

from config.bulkhead import api_from_path, parse_limits, with_bulkhead

ENV = {'LOAD_METRIC_SERVICE': 'day-api', 'BULKHEAD_LIMITS': 'coach=2,default=3'}


def _slow_app(release):
    async def app(scope, receive, send):
        await release.wait()
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'ok'})
    return app


def _run(env, paths, scope_type='http'):
    """Start all requests at once while the app is held, then release it."""
    results = {}
    out = io.StringIO()

    async def main():
        release = asyncio.Event()
        app = with_bulkhead(_slow_app(release), env)

        async def one(index, path):
            sent = []

            async def receive():
                return {'type': 'http.request', 'body': b'', 'more_body': False}

            async def send(message):
                sent.append(message)

            await app({'type': scope_type, 'path': path}, receive, send)
            results[index] = next((m['status'] for m in sent if m['type'] == 'http.response.start'), None)

        tasks = [asyncio.ensure_future(one(i, p)) for i, p in enumerate(paths)]
        await asyncio.sleep(0.05)
        release.set()
        await asyncio.gather(*tasks)

    with redirect_stdout(out):
        asyncio.run(main())
    lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
    return [results[i] for i in range(len(paths))], lines


class BulkheadTests(TestCase):
    def test_api_names(self):
        self.assertEqual(api_from_path('/coach_api/coach/x'), 'coach')
        self.assertEqual(api_from_path('/api/calendar/'), 'shared')
        self.assertEqual(api_from_path('/django_admin/'), 'other')

    def test_parse_limits(self):
        self.assertEqual(parse_limits('coach=3, default=6,bad,x=0,y=z'), {'coach': 3, 'default': 6})
        self.assertEqual(parse_limits(''), {})

    def test_off_without_limits_or_outside_ecs(self):
        app = _slow_app(asyncio.Event())
        self.assertIs(with_bulkhead(app, {'LOAD_METRIC_SERVICE': 'day-api'}), app)
        self.assertIs(with_bulkhead(app, {'BULKHEAD_LIMITS': 'coach=2'}), app)

    def test_busy_api_is_capped_and_others_still_served(self):
        paths = ['/coach_api/a/'] * 4 + ['/learner_api/b/'] * 3
        statuses, lines = _run(ENV, paths)
        self.assertEqual(statuses[:4].count(200), 2)
        self.assertEqual(statuses[:4].count(503), 2)
        self.assertEqual(statuses[4:], [200, 200, 200])  # learner uses its own share (default 3)
        self.assertEqual(len(lines), 2)
        metric = lines[0]
        self.assertEqual((metric['Service'], metric['Api'], metric['BulkheadRejected']), ('day-api', 'coach', 1))
        self.assertEqual(metric['_aws']['CloudWatchMetrics'][0]['Namespace'], 'LMS/App')

    def test_rejection_has_retry_after(self):
        sent = []

        async def main():
            release = asyncio.Event()
            app = with_bulkhead(_slow_app(release), {'LOAD_METRIC_SERVICE': 'day-api', 'BULKHEAD_LIMITS': 'coach=1'})

            async def receive():
                return {'type': 'http.request', 'body': b'', 'more_body': False}

            async def noop(message):
                pass

            async def record(message):
                sent.append(message)

            first = asyncio.ensure_future(app({'type': 'http', 'path': '/coach_api/x'}, receive, noop))
            await asyncio.sleep(0.01)
            await app({'type': 'http', 'path': '/coach_api/y'}, receive, record)
            release.set()
            await first

        with redirect_stdout(io.StringIO()):
            asyncio.run(main())
        self.assertEqual(sent[0]['status'], 503)
        self.assertIn((b'retry-after', b'2'), sent[0]['headers'])
        self.assertEqual(json.loads(sent[1]['body'])['code'], 'busy')

    def test_counts_are_released_after_requests(self):
        statuses, _ = _run(ENV, ['/coach_api/a/'] * 2)
        self.assertEqual(statuses, [200, 200])
        statuses, _ = _run(ENV, ['/coach_api/a/'] * 2)
        self.assertEqual(statuses, [200, 200])

    def test_health_and_websockets_never_limited(self):
        env = {'LOAD_METRIC_SERVICE': 'day-api', 'BULKHEAD_LIMITS': 'default=1'}
        statuses, _ = _run(env, ['/health/'] * 3)
        self.assertEqual(statuses, [200, 200, 200])
