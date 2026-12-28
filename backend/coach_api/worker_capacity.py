"""Optional Fargate idling. PostgreSQL owns jobs, Valkey only carries wake signals.

A worker can request sleep only at the barrier between jobs. An independent
Step Functions execution owns the timer before the service can scale in.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
import os
import threading
from time import monotonic, time

log = logging.getLogger(__name__)
ROUTES = {'coach': 'coach', 'jobs': 'coach', 'activity': 'coach', 'session': 'session'}
QUIET = 60
MIN_GAP = 360
PREWARM = 120
MAX_SLEEP = 900


def machine(service, mode):
    return os.environ.get(f'LMS_{service.upper()}_{mode}_ARN', '')


@lru_cache(maxsize=1)
def _client():
    import boto3
    from botocore.config import Config
    return boto3.client('stepfunctions', config=Config(
        connect_timeout=0.5, read_timeout=1, retries={'total_max_attempts': 1}))


def _start(arn, name, payload):
    _client().start_execution(stateMachineArn=arn, name=name, input=json.dumps(payload))


def wake(service):
    """A time-bucket name coalesces concurrent cold wake requests across replicas."""
    arn = machine(service, 'WAKE')
    if not arn:
        return
    try:
        _start(arn, f'wake-{int(time()) // 5}', {})
    except Exception as error:
        if getattr(error, 'response', {}).get('Error', {}).get('Code') != 'ExecutionAlreadyExists':
            log.error('Worker wake deferred to watchdog service=%s reason=%s', service, type(error).__name__)


def publish(client, topics, channel):
    """Order the recent-event marker before publish and check for a concurrent drain.

    If the publisher wins the race, the worker sees "recent" and stays up.
    If the drain wins, the publisher requests an independent wake even
    while the old subscriber is still connected. Both markers expire.
    """
    routes = {topic: ROUTES[topic] for topic in topics
              if topic in ROUTES and machine(ROUTES[topic], 'WAKE')}
    services = set(routes.values())
    try:
        with client().pipeline(transaction=False) as pipe:
            for service in sorted(services):
                pipe.set(channel(service) + ':recent', '1', ex=QUIET)
            for topic in topics:
                pipe.publish(channel(topic), 'wake')
            for service in sorted(services):
                pipe.get(channel(service) + ':draining')
            replies = pipe.execute()
        if not services:
            return
        counts = replies[len(services):len(services)+len(topics)]
        cold = {routes[key] for key, count in zip(topics, counts) if key in routes and not count}
        cold.update(s for s, draining in zip(sorted(services), replies[-len(services):]) if draining)
    except Exception as exc:
        log.warning('Worker signal unavailable (%s). Saved work awaits recovery.', type(exc).__name__)
        cold = services
    for service in sorted(cold):
        wake(service)


def _identity(service):
    # The URI comes from ECS, never from the request or the event.
    import requests
    base = os.environ.get('ECS_CONTAINER_METADATA_URI_V4', '')
    if not base.startswith('http://169.254.170.2/v4/'):
        raise ValueError('ECS metadata required')
    with requests.Session() as http:
        http.trust_env = False
        response = http.get(base + '/task', timeout=1, allow_redirects=False)
        response.raise_for_status()
        task = response.json()
    if task.get('ServiceName') and task['ServiceName'] != {'coach': 'coach-jobs', 'session': 'session-worker'}[service]:
        raise ValueError('Wrong service')
    return task['TaskARN']


def _stamp(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class IdleBarrier:
    """Each lane votes only while actually waiting. No claim may start after drain."""
    def __init__(self):
        self.lock = threading.Lock()
        self.waits = {}
        self.draining = False
        self.retry_at = 0
        self.since = monotonic()

    @contextmanager
    def waiting(self, signal, seconds):
        with self.lock:
            self.waits[signal] = monotonic() + seconds
        try:
            yield
        finally:
            with self.lock:
                del self.waits[signal]
                self.since = monotonic()

    def wait(self, signal, seconds):
        if not machine('coach', 'PARK'):
            signal.wait(seconds)
            return False
        with self.waiting(signal, seconds):
            signal.wait(seconds)
        return self.draining

    def park(self, service, seconds, signal, connected, lanes=0):
        arn = machine(service, 'PARK')
        if not arn or not machine(service, 'WAKE') or not connected.is_set():
            return False
        with self.lock:
            now = monotonic()
            if (self.draining or now < self.retry_at or now - self.since < QUIET
                    or len(self.waits) != lanes or signal.is_set() or any(e.is_set() for e in self.waits)):
                return False
            remaining = min([seconds, MAX_SLEEP] + [deadline-now for deadline in self.waits.values()])
            if remaining < MIN_GAP:
                return False
            from . import graph_wakeup
            self.retry_at = now + QUIET
            try:
                task = _identity(service)
                key = graph_wakeup.channel(service)
                client = graph_wakeup._publisher()
                if client.get(key + ':recent'):
                    return False
                if not client.set(key + ':draining', '1', ex=120):
                    return False
                if (client.get(key + ':recent') or signal.is_set() or any(e.is_set() for e in self.waits)
                        or not connected.is_set()):
                    return False
            except Exception as exc:
                log.warning('Staying awake service=%s reason=%s', service, type(exc).__name__)
                return False
            # From this point even an ambiguous network timeout must freeze new claims.
            # ECS replaces the task if the controller failed before reducing desiredCount.
            self.draining = True
            stamp = time()
            data = {'task': task, 'validUntil': _stamp(stamp + 20),
                    'wakeAt': _stamp(stamp + remaining - (monotonic()-now) - PREWARM)}
            try:
                _start(arn, 'park-' + task.rsplit('/', 1)[-1], data)
                log.info('Worker draining service=%s wake_in=%d', service, remaining-PREWARM)
            except Exception as exc:
                code = getattr(exc, 'response', {}).get('Error', {}).get('Code')
                if code in {'AccessDeniedException', 'StateMachineDoesNotExist', 'InvalidArn', 'AccessDenied'}:
                    self.draining = False
                    self.retry_at = monotonic() + MAX_SLEEP
                    log.error('Worker park refused service=%s reason=%s', service, code)
                    return False
                log.error('Worker park uncertain service=%s reason=%s', service, type(exc).__name__)
                wake(service)
            return True


coach = IdleBarrier()


def scan_due(name, register, period):
    """Restore the last successful full discovery deadline across cold starts."""
    from . import graph_wakeup
    if not machine('coach', 'PARK'):
        register()
        return period
    try:
        key = graph_wakeup.channel('coach') + ':scan:' + name
        deadline = float(graph_wakeup._publisher().get(key) or 0)
        remaining = deadline - time()
        if 0 < remaining <= period:
            return remaining
    except Exception as exc:
        log.warning('Discovery deadline unavailable (%s)', type(exc).__name__)
        register()
        return period
    register()
    try:
        graph_wakeup._publisher().set(key, str(time()+period), ex=period)
    except Exception as exc:
        log.warning('Discovery deadline not saved (%s)', type(exc).__name__)
    return period
