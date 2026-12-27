"""Valkey signals committed work. The database remains authoritative, including after disconnects."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from hashlib import sha256
import logging
import os
import threading
from time import monotonic, time

from django.conf import settings
from django.db import transaction

from . import graph_delivery

log = logging.getLogger(__name__)
TOPICS = frozenset(('coach', 'jobs', 'mail', 'session', 'activity', 'quality'))
RECOVERY_SECONDS = 900
_batch = ContextVar('graph_wakes', default=None)


def enabled():
    return (graph_delivery.enabled() and os.environ.get('LMS_GRAPH_WAKEUPS', '').lower() == 'true'
            and bool(getattr(settings, 'CACHE_URL', '')) and bool(os.environ.get('FRONTEND_URL')))


def idle_wait(seconds):
    """Group empty-queue reads by UTC quarter hour. Never postpone a stored deadline."""
    # Allow for query latency when computing a 900-second window.
    if seconds < RECOVERY_SECONDS - 3 or os.environ.get('LMS_IDLE_COALESCE', '').lower() != 'true':
        return seconds
    until_boundary = RECOVERY_SECONDS - time() % RECOVERY_SECONDS
    # Avoid a second check immediately before the next window.
    return min(seconds, RECOVERY_SECONDS if until_boundary < 5 else until_boundary)


def channel(topic):
    if topic not in TOPICS:
        raise ValueError('Unknown worker type.')
    origin = os.environ['FRONTEND_URL'].rstrip('/')
    return 'lms:work:v1:' + sha256(origin.encode()).hexdigest()[:20] + ':' + topic


def _client(*, listener=False):
    from redis import Redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry
    connect = getattr(settings, 'CACHE_SOCKET_CONNECT_TIMEOUT_SECONDS', 0.2)
    timeout = getattr(settings, 'CACHE_SOCKET_TIMEOUT_SECONDS', 0.3)
    return Redis.from_url(settings.CACHE_URL, socket_connect_timeout=max(1, connect) if listener else connect,
                          socket_timeout=None if listener else timeout, socket_keepalive=True,
                          health_check_interval=0, retry=Retry(NoBackoff(), 0))


@lru_cache(maxsize=1)
def _publisher():
    return _client()


def _publish(topics):
    # The commit already succeeded. Losing the wake signal must never roll it back.
    from .worker_capacity import publish
    publish(_publisher, topics, channel)


def notify(topic, *, using='default'):
    if not enabled():
        return
    pending = _batch.get()
    if pending is not None and using == 'default':
        pending.add(topic)
    else:
        transaction.on_commit(lambda: _publish([topic]), using=using)


@contextmanager
def batch():
    pending = set()
    token = _batch.set(pending)
    try:
        yield
        if pending:
            transaction.on_commit(lambda: _publish(sorted(pending)))
    finally:
        _batch.reset(token)


class Listener:
    """One subscriber per long-running worker. Never start a connection on import."""
    def __init__(self, **callbacks):
        self.callbacks = callbacks
        self.connected = threading.Event()
        self.closed = threading.Event()
        self.thread = None

    def start(self):
        if enabled() and self.thread is None:
            self.thread = threading.Thread(target=self._listen, daemon=True, name='graph-wake')
            self.thread.start()
        return self

    def _listen(self):
        callbacks = {channel(topic).encode(): callback for topic, callback in self.callbacks.items()}
        pause = 1
        while not self.closed.is_set():
            try:
                with _client(listener=True) as client, client.pubsub() as stream:
                    stream.subscribe(*[key.decode() for key in callbacks])
                    next_probe = monotonic() + RECOVERY_SECONDS
                    waiting_for_pong = False
                    while not self.closed.is_set():
                        message = stream.get_message(timeout=10)
                        if message and message['type'] == 'subscribe' and message['data'] == len(callbacks):
                            self.connected.set()
                            pause = 1
                            for callback in callbacks.values():
                                callback()  # Catch up after a gap.
                        elif message and message['type'] == 'message' and message['data'] == b'wake':
                            callbacks[message['channel']]()
                        elif message and message['type'] == 'pong':
                            waiting_for_pong = False
                            next_probe = monotonic() + RECOVERY_SECONDS
                        if monotonic() >= next_probe:
                            if waiting_for_pong:
                                raise TimeoutError('Worker signal heartbeat expired')
                            stream.ping()
                            waiting_for_pong = True
                            next_probe = monotonic() + 30
            except Exception as exc:
                was_connected = self.connected.is_set()
                self.connected.clear()
                log.warning('Worker signal disconnected (%s). Using local recovery.', type(exc).__name__)
                if was_connected:
                    for callback in callbacks.values():
                        callback()
                self.closed.wait(pause)
                pause = min(pause * 2, 120)
        self.connected.clear()

    def close(self):
        self.closed.set()
