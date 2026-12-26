"""High-resolution load metric for AWS auto scaling (ECS staging/production).

ECS reports CPU once a minute and late, so CPU alarms notice a surge only
minutes after it starts. Every 10 seconds each worker process measures its
average requests in progress. The optional task collector packs separate
values into one CloudWatch Embedded Metric Format line on stdout. The
awslogs driver ships it and CloudWatch extracts the high-resolution metric
``LMS/App ConcurrentRequests`` (dimension ``Service``), which a 10-second
alarm uses to add tasks (infrastructure/autoscaling.tf).

A worker runs Django's sync views one at a time, so a value above ~1 means
requests are queueing. Every worker reports even when idle, so the number of
reports per minute also tells auto scaling how many tasks are running (the
"busy tasks + 2" rule). Only active when ``LOAD_METRIC_SERVICE`` is set (ECS
sets it to the service name); locally the app is passed through unchanged.
WebSockets and ``/health/`` are not counted; the load balancer's first health
check starts the reporter in a new worker.
"""

from contextlib import ExitStack, contextmanager
import json
import logging
import os
import socket
import struct
import threading
import time

from config.health import HEALTH_PATH

NAMESPACE = 'LMS/App'
METRIC = 'ConcurrentRequests'
INTERVAL_SECONDS = 10


class _Load:
    def __init__(self):
        self._lock = threading.Lock()
        self._in_flight = 0
        self._request_seconds = 0.0
        self._since = time.monotonic()

    def _advance(self, now):
        self._request_seconds += self._in_flight * (now - self._since)
        self._since = now

    def change(self, delta):
        with self._lock:
            self._advance(time.monotonic())
            self._in_flight += delta

    def take(self, interval):
        with self._lock:
            self._advance(time.monotonic())
            value, self._request_seconds = self._request_seconds / interval, 0.0
        return value


# Uvicorn starts each child in a fresh interpreter. Its launcher installs the
# sending side of a private datagram socket before loading the ASGI application.
_sender = None
_SAMPLE = struct.Struct('!Qd')
_BATCH_SECONDS = 0.5
_MAX_SAMPLES = 100  # CloudWatch EMF limit per metric target


def install_sender(sender):
    global _sender
    if sender is not None:
        sender.setblocking(False)
    _sender = sender


def _emit(service, timestamp, values):
    print(json.dumps({
        '_aws': {
            'Timestamp': timestamp,
            'CloudWatchMetrics': [{
                'Namespace': NAMESPACE,
                'Dimensions': [['Service']],
                'Metrics': [{'Name': METRIC, 'Unit': 'Count', 'StorageResolution': 1}],
            }],
        },
        'Service': service,
        METRIC: values[0] if len(values) == 1 else values,
    }, separators=(',', ':')), flush=True)


def _submit(service, timestamp, value):
    if _sender is not None:
        try:
            _sender.send(_SAMPLE.pack(timestamp, value))
            return
        except OSError:
            # A full socket or stopped collector must never block a web worker.
            pass
    _emit(service, timestamp, [value])


def _collect(service, reader, stop):
    values = []
    timestamp = None
    deadline = 0
    try:
        while True:
            if values and time.monotonic() >= deadline:
                _emit(service, timestamp, values)
                values = []
            if stop.is_set() and not values:
                reader.settimeout(0.05)
            else:
                reader.settimeout(max(0.001, deadline - time.monotonic()) if values else None)
            try:
                packet = reader.recv(_SAMPLE.size)
            except TimeoutError:
                if stop.is_set():
                    break
                continue
            if not packet:
                break
            stamp, value = _SAMPLE.unpack(packet)
            if values and (len(values) >= _MAX_SAMPLES or stamp // 10000 != timestamp // 10000):
                _emit(service, timestamp, values)
                values = []
            if not values:
                timestamp = stamp
                deadline = time.monotonic() + _BATCH_SECONDS
            values.append(value)
    except (OSError, struct.error) as error:
        logging.getLogger(__name__).warning('Load collection stopped (%s)', type(error).__name__)
    finally:
        reader.close()
        if values:
            _emit(service, timestamp, values)


@contextmanager
def task_collector():
    """Only the multi-worker launcher owns a reader. No public port or shared filesystem."""
    service = os.environ.get('LOAD_METRIC_SERVICE')
    if not service or os.environ.get('LMS_BATCH_LOAD_METRICS', '').lower() != 'true':
        yield None
        return
    stop = threading.Event()
    with ExitStack() as stack:
        try:
            reader, writer = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
            stack.enter_context(reader)
            stack.enter_context(writer)
            writer.setblocking(False)
            collector = threading.Thread(target=_collect, args=(service, reader, stop), daemon=True,
                                         name='cloudwatch-load')
            collector.start()
        except (AttributeError, OSError, RuntimeError, ValueError) as error:
            logging.getLogger(__name__).warning('Using individual load samples (%s)', type(error).__name__)
            yield None
            return
        try:
            yield writer
        finally:
            stop.set()
            try:
                writer.send(b'')  # Stop after earlier samples have been read.
            except OSError as error:
                logging.getLogger(__name__).warning('Load collector shutdown (%s)', type(error).__name__)
            collector.join(timeout=2)


def _report(service, load):
    previous = time.monotonic()
    while True:
        # Align process samples to the same alarm window. Each live process
        # still contributes exactly one value, including zero, per full interval.
        if _sender is None:
            time.sleep(INTERVAL_SECONDS)
        else:
            time.sleep(INTERVAL_SECONDS - time.time() % INTERVAL_SECONDS)
        now = time.monotonic()
        elapsed = max(0.001, now - previous) if _sender is not None else INTERVAL_SECONDS
        previous = now
        _submit(service, int(time.time() * 1000), round(load.take(elapsed), 3))


def with_load_metric(app):
    service = os.environ.get('LOAD_METRIC_SERVICE', '')
    if not service:
        return app

    load = _Load()
    started = threading.Event()

    async def application(scope, receive, send):
        # Started in the worker process on its first HTTP request or health
        # check (Uvicorn workers are separate processes)
        if scope['type'] == 'http' and not started.is_set():
            started.set()
            threading.Thread(target=_report, args=(service, load), daemon=True).start()
        if scope['type'] != 'http' or scope.get('path') == HEALTH_PATH:
            await app(scope, receive, send)
            return
        load.change(1)
        try:
            await app(scope, receive, send)
        finally:
            load.change(-1)

    return application
