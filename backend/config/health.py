"""Liveness endpoint for the AWS load balancer (ECS staging/production).

``GET /health/`` is answered here, outside Django, before any middleware or
scheduler wrapper runs. The load balancer calls each task by its private IP,
which is never in ALLOWED_HOSTS, so a Django view would answer 400. The
response only says "this process accepts HTTP"; it deliberately touches no
database, cache or external service, so a Neon or Valkey hiccup does not make
the load balancer kill every task at once.

Start-up hold (HEALTH_READY_AFTER_SECONDS, default 0 = off): for that many
seconds after the container's server started, ``/health/`` answers 503
"starting", so the load balancer sends a new task no traffic while its
workers are still loading Django and warming caches. night-api (1 vCPU,
8 workers) sits at 100% CPU for about two minutes after it starts, and the
requests it took in that time waited 18-49 s (p95, 19:45-19:48, 2-4 Dec
2026). The service's health check grace period must be longer than the hold,
or ECS replaces the task for failing its health checks. The start time comes
from config/serve.py (LMS_SERVER_STARTED_AT), so a worker restarted later in
the task's life does not hold traffic back again.

Every other request, WebSocket and lifespan event is passed through unchanged.
"""

import os
import time

HEALTH_PATH = '/health/'
SERVER_STARTED_ENV = 'LMS_SERVER_STARTED_AT'  # set by config/serve.py


def _number(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def ready_at(environ=None, now=None):
    """The time from which /health/ answers 200 (0 = always)."""
    environ = os.environ if environ is None else environ
    hold = max(0.0, _number(environ.get('HEALTH_READY_AFTER_SECONDS'), 0.0))
    if not hold:
        return 0.0
    started = _number(environ.get(SERVER_STARTED_ENV), None)
    if started is None:
        started = time.time() if now is None else now  # no launcher: this process's start
    return started + hold


async def _respond(send, status, body):
    await send({
        'type': 'http.response.start',
        'status': status,
        'headers': [
            (b'content-type', b'text/plain'),
            (b'cache-control', b'no-store'),
        ],
    })
    await send({'type': 'http.response.body', 'body': body})


def with_health_check(app):
    ready_from = ready_at()

    async def application(scope, receive, send):
        if scope['type'] == 'http' and scope.get('path') == HEALTH_PATH:
            if ready_from and time.time() < ready_from:
                await _respond(send, 503, b'starting')
            else:
                await _respond(send, 200, b'ok')
            return
        await app(scope, receive, send)

    return application
