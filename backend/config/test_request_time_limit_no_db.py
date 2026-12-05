"""config/request_time_limit.py: a JSON 504 before CloudFront's 60 s cut-off."""

import asyncio
import json
from unittest import TestCase

from config.request_time_limit import with_request_time_limit

LIMIT = {'REQUEST_TIME_LIMIT_SECONDS': '0.2'}


def _app(delay, *, stream_first=False, body=b'ok'):
    async def app(scope, receive, send):
        await receive()
        if stream_first:
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await asyncio.sleep(delay)
            await send({'type': 'http.response.body', 'body': body})
            return
        await asyncio.sleep(delay)
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': body})
    return app


def _call(app, path='/learner_api/x/', scope_type='http', receive_messages=None):
    sent = []
    messages = list(receive_messages or [{'type': 'http.request', 'body': b'', 'more_body': False}])

    async def receive():
        if messages:
            item = messages.pop(0)
            if 'delay' in item:
                await asyncio.sleep(item.pop('delay'))
            return item
        await asyncio.sleep(3600)

    async def send(message):
        sent.append(message)

    async def run():
        await app({'type': scope_type, 'path': path, 'method': 'GET'}, receive, send)
        await asyncio.sleep(0.05)  # let a cancelled inner task settle

    asyncio.run(run())
    return sent


def _status(sent):
    return next(m['status'] for m in sent if m['type'] == 'http.response.start')


class RequestTimeLimitTests(TestCase):
    def test_off_by_default(self):
        app = _app(0)
        self.assertIs(with_request_time_limit(app, {}), app)
        self.assertIs(with_request_time_limit(app, {'REQUEST_TIME_LIMIT_SECONDS': 'soon'}), app)

    def test_fast_request_unchanged(self):
        sent = _call(with_request_time_limit(_app(0.01), LIMIT))
        self.assertEqual(_status(sent), 200)
        self.assertEqual(sent[-1]['body'], b'ok')

    def test_slow_request_gets_json_504_and_is_logged(self):
        with self.assertLogs('observability', 'WARNING') as logs:
            sent = _call(with_request_time_limit(_app(1.0), LIMIT))
        self.assertEqual(_status(sent), 504)
        self.assertEqual(json.loads(sent[1]['body'])['code'], 'request_time_limit')
        self.assertEqual(len(sent), 2)  # the late 200 from the app is never sent
        record = logs.records[0]
        self.assertEqual((record.event, record.path, record.status_code), ('request_time_limit', '/learner_api/x/', 504))

    def test_started_response_is_not_cut(self):
        sent = _call(with_request_time_limit(_app(0.5, stream_first=True), LIMIT))
        self.assertEqual(_status(sent), 200)
        self.assertEqual(sent[-1]['body'], b'ok')

    def test_upload_time_does_not_count(self):
        chunks = [{'type': 'http.request', 'body': b'a', 'more_body': True, 'delay': 0.15} for _ in range(3)]
        chunks.append({'type': 'http.request', 'body': b'b', 'more_body': False})

        async def reads_body(scope, receive, send):
            while (await receive()).get('more_body'):
                pass
            await send({'type': 'http.response.start', 'status': 201, 'headers': []})
            await send({'type': 'http.response.body', 'body': b''})

        sent = _call(with_request_time_limit(reads_body, LIMIT), receive_messages=chunks)
        self.assertEqual(_status(sent), 201)

    def test_health_websocket_and_exempt_paths_are_not_limited(self):
        exempt = dict(LIMIT, REQUEST_TIME_LIMIT_EXEMPT_PATHS='/learner_api/export/, /coach_api/report/')
        app = with_request_time_limit(_app(0.4), exempt)
        self.assertEqual(_status(_call(app, path='/health/')), 200)
        self.assertEqual(_status(_call(app, path='/coach_api/report/x')), 200)
        self.assertEqual(_status(_call(app, path='/learner_api/export/1')), 200)
        self.assertEqual(_status(_call(app, path='/learner_api/other/')), 504)

    def test_app_error_still_raises(self):
        async def broken(scope, receive, send):
            await receive()
            raise RuntimeError('boom')

        with self.assertRaises(RuntimeError):
            _call(with_request_time_limit(broken, LIMIT))
