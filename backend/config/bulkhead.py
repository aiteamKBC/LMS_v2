"""Per-API bulkhead for the shared services (day-api, night-api) — V2 step H6.

day-api serves five APIs (learner, login, curriculum, coach, engagement) with
the same worker processes, and each worker runs Django's sync views one at a
time. If one API gets slow or very busy, its requests queue in every worker,
and sign-in and learner pages wait behind them.

BULKHEAD_LIMITS caps how many requests of one API may be in progress
(running or queued) in one worker process, e.g.::

    BULKHEAD_LIMITS="coach=3,engagement=3,curriculum=4,default=6"

``default`` applies to every API not named; 0 or a missing entry = no cap.
Unset or empty (the default) = off. Over the cap, the request gets a fast
``503`` with ``Retry-After``, and one CloudWatch Embedded Metric Format line
is printed: ``LMS/App BulkheadRejected`` with dimensions Service and Api.
day-api is sized for a normal day; the on-demand alarms (infrastructure
on_demand.tf) can start the busy API's own service when its rejections
appear, so the peak moves there instead of growing day-api.

WebSockets and /health/ are never limited. Only active when
LOAD_METRIC_SERVICE is set (ECS); locally the app is passed through.
"""

from __future__ import annotations

import json
import os
import time

from config.health import HEALTH_PATH

NAMESPACE = 'LMS/App'
METRIC = 'BulkheadRejected'
RETRY_AFTER_SECONDS = 2
BODY = json.dumps({
    'detail': 'This part of the site is very busy. Please try again in a few seconds.',
    'code': 'busy',
}).encode()


def api_from_path(path: str) -> str:
    """'/learner_api/courses/' -> 'learner'; '/api/...' -> 'shared'; else 'other'.
    Same rule as config/tracing.py (branch feat/request-tracing)."""
    first = (path or '').lstrip('/').split('/', 1)[0]
    if first.endswith('_api') and len(first) > 4:
        return first[:-4]
    if first == 'api':
        return 'shared'
    return 'other'


def parse_limits(text: str) -> dict[str, int]:
    limits = {}
    for item in (text or '').split(','):
        name, _, value = item.partition('=')
        name = name.strip()
        try:
            number = int(value)
        except ValueError:
            continue
        if name and number > 0:
            limits[name] = number
    return limits


def _report(service, api, path):
    print(json.dumps({
        '_aws': {
            'Timestamp': int(time.time() * 1000),
            'CloudWatchMetrics': [{
                'Namespace': NAMESPACE,
                'Dimensions': [['Service', 'Api']],
                'Metrics': [{'Name': METRIC, 'Unit': 'Count'}],
            }],
        },
        'Service': service,
        'Api': api,
        METRIC: 1,
        'event': 'bulkhead_rejected',
        'path': path,
    }), flush=True)


async def _reject(send):
    await send({
        'type': 'http.response.start',
        'status': 503,
        'headers': [
            (b'content-type', b'application/json'),
            (b'retry-after', str(RETRY_AFTER_SECONDS).encode()),
            (b'cache-control', b'no-store'),
        ],
    })
    await send({'type': 'http.response.body', 'body': BODY})


def with_bulkhead(app, environ=None):
    environ = os.environ if environ is None else environ
    service = environ.get('LOAD_METRIC_SERVICE', '')
    limits = parse_limits(environ.get('BULKHEAD_LIMITS', ''))
    if not service or not limits:
        return app

    default = limits.get('default', 0)
    in_flight: dict[str, int] = {}  # per worker process; one event loop, so no lock needed

    async def application(scope, receive, send):
        path = scope.get('path', '')
        if scope['type'] != 'http' or path == HEALTH_PATH:
            await app(scope, receive, send)
            return
        api = api_from_path(path)
        cap = limits.get(api, default)
        current = in_flight.get(api, 0)
        if cap and current >= cap:
            # Answer at once, without reading the body (Uvicorn closes the
            # connection if an upload was left unread)
            _report(service, api, path)
            await _reject(send)
            return
        in_flight[api] = current + 1
        try:
            await app(scope, receive, send)
        finally:
            in_flight[api] -= 1

    return application
