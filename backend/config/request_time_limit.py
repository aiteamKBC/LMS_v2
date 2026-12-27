"""Answer 504 when a request runs longer than the site can wait (V2 step E4).

CloudFront gives up on the browser after 60 seconds (origin read timeout in
infrastructure/cloudfront.tf) and shows its own error page, while the server
keeps working and never logs the request (the http_request log line is only
written when the view returns). The load balancer waits 300 s, because chat
WebSockets and large uploads need it, so it doesn't help either.

REQUEST_TIME_LIMIT_SECONDS (default 0 = off; ECS: 55) makes the app answer
first: when the response hasn't started that many seconds after the request
body arrived, the browser gets a JSON 504 the frontend can show, and a
``request_time_limit`` line is logged with the method and path, so the slow
endpoints show up in CloudWatch.

What it does not do: stop the view. Django runs sync views in a thread that
can't be interrupted, so the work carries on until it finishes, its own
time limits fire (database statement_timeout, outbound call timeouts), or it
fails. Long work belongs in a background job (V2 step E3).

Not limited: WebSockets, /health/, responses that have already started
(streaming, file downloads), the time spent receiving a large upload, and
the path prefixes in REQUEST_TIME_LIMIT_EXEMPT_PATHS (comma-separated).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time

from config.health import HEALTH_PATH

logger = logging.getLogger('observability')

BODY = json.dumps({
    'detail': 'This is taking longer than expected. Please try again in a minute.',
    'code': 'request_time_limit',
}).encode()


def _settings(environ=None):
    environ = os.environ if environ is None else environ
    try:
        limit = float(environ.get('REQUEST_TIME_LIMIT_SECONDS', '0') or 0)
    except ValueError:
        limit = 0.0
    exempt = tuple(p.strip() for p in environ.get('REQUEST_TIME_LIMIT_EXEMPT_PATHS', '').split(',') if p.strip())
    return max(0.0, limit), exempt


def with_request_time_limit(app, environ=None):
    limit, exempt = _settings(environ)
    if not limit:
        return app

    async def application(scope, receive, send):
        path = scope.get('path', '')
        if scope['type'] != 'http' or path == HEALTH_PATH or path.startswith(exempt):
            await app(scope, receive, send)
            return

        body_received = asyncio.Event()
        state = {'started': False, 'timed_out': False}

        async def tracking_receive():
            message = await receive()
            if message['type'] != 'http.request' or not message.get('more_body', False):
                body_received.set()
            return message

        async def tracking_send(message):
            if state['timed_out']:
                return  # the browser already has the 504
            if message['type'] == 'http.response.start':
                state['started'] = True
            await send(message)

        task = asyncio.ensure_future(app(scope, tracking_receive, tracking_send))
        try:
            await _run(task, body_received, state, limit, scope, path, send)
        except asyncio.CancelledError:
            task.cancel()  # the server cancelled us (browser gone): don't leave the request running
            raise

    return application


async def _run(task, body_received, state, limit, scope, path, send):
    # The clock starts once the request body is in, so a slow upload isn't cut off
    body_wait = asyncio.ensure_future(body_received.wait())
    await asyncio.wait({task, body_wait}, return_when=asyncio.FIRST_COMPLETED)
    body_wait.cancel()
    if not task.done():
        started_at = time.monotonic()
        await asyncio.wait({task}, timeout=limit)
        if not task.done() and not state['started']:
            state['timed_out'] = True
            logger.warning(
                'request_time_limit',
                extra={
                    'event': 'request_time_limit',
                    'method': scope.get('method', ''),
                    'path': path,
                    'status_code': 504,
                    'latency_ms': round((time.monotonic() - started_at) * 1000, 1),
                },
            )
            await send({
                'type': 'http.response.start',
                'status': 504,
                'headers': [(b'content-type', b'application/json'), (b'cache-control', b'no-store')],
            })
            await send({'type': 'http.response.body', 'body': BODY})
            task.cancel()  # Django stops waiting; a sync view's thread finishes on its own
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
            return
    await task  # done, or a response that has already started: let it finish
