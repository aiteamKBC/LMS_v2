"""Start the web server (Uvicorn) in the ECS containers, and restart worker
processes whose memory has grown too large.

Why: a Python worker keeps the memory it grows into, so a container's memory
only goes up during the day. On 4 Dec 2026 a day-api task reached 9.8 GB of
its 10 GB; the kernel then killed workers in the middle of requests (502s
and 500s), and at 100% Fargate stops the whole task.

What it does: it starts the same server as
``uvicorn config.asgi:application --workers N --proxy-headers
--forwarded-allow-ips '*' --lifespan off``. With 2 or more workers, each
worker also checks its own memory (RSS) every WORKER_MEMORY_CHECK_SECONDS.
When a worker is over the limit it stops taking new connections, finishes
the requests it already has, and exits. Uvicorn's parent process then starts
a fresh worker in its place, so "Child process [N] died" in the log is
expected after a "restarting this worker" line. The parent keeps the
listening socket open, so the other workers keep serving and no connection
is refused.

Only one worker per container restarts at a time, and not more often than
every WORKER_RECYCLE_COOLDOWN_SECONDS (a lock file in /tmp), so a busy
container never loses several workers at once. A worker is never restarted
in its first WORKER_MIN_UPTIME_SECONDS, so a limit set too low cannot cause
a restart loop.

Settings (environment):
  WORKER_MAX_MEMORY_MB   memory per worker that triggers a restart. Unset:
                         80% of the task's memory (ECS task metadata)
                         divided by the workers, e.g. 10 GB / 8 workers =
                         1024 MB. 0 turns restarts off.
  WORKER_MEMORY_CHECK_SECONDS      default 15
  WORKER_MIN_UPTIME_SECONDS        default 300
  WORKER_RECYCLE_COOLDOWN_SECONDS  default 60
  WORKER_GRACEFUL_SHUTDOWN_SECONDS default 120: a restarting worker waits
                         this long for its open requests, then cancels them

Patient worker health checks: Uvicorn's parent pings every worker and kills
any that doesn't answer within 5 seconds. A worker that is still loading
Django on a busy CPU can't answer that fast, so new tasks killed and
restarted their own workers for their first 1-2 minutes (night-api, 2-5 Dec
2026: up to 12 kills per task, the first at +5 s after start), which made
start-up even slower. With 2 or more workers this launcher uses a supervisor
that gives each new worker WORKER_BOOT_GRACE_SECONDS (default 180) before
pinging it, and then waits WORKER_PING_TIMEOUT_SECONDS (default 30) for an
answer. A worker that has really exited is still replaced at once.

With 1 worker (local runs, the CI smoke test, chat), this is plain Uvicorn,
as before.
"""

from __future__ import annotations

import fcntl
import functools
import json
import logging
import os
import random
import tempfile
import threading
import time
import urllib.request
from typing import NamedTuple

import uvicorn
from uvicorn.supervisors import Multiprocess
from uvicorn.supervisors.multiprocess import Process

logger = logging.getLogger('uvicorn.error')

APP = 'config.asgi:application'
SERVER_STARTED_ENV = 'LMS_SERVER_STARTED_AT'  # read by config/health.py
TASK_MEMORY_SHARE = 0.8  # share of the task's memory the workers may use together
SMALLEST_LIMIT_MB = 256  # a fresh worker uses ~150-250 MB; below this, restarts would never help


class RecycleOptions(NamedTuple):
    limit_mb: int
    check_seconds: float
    min_uptime_seconds: float
    cooldown_seconds: float
    lock_path: str


def _env_number(name: str, default: float) -> float:
    value = os.environ.get(name, '').strip()
    if not value:
        return default
    try:
        return float(value)
    except ValueError:
        logger.warning('%s=%r is not a number; using %s', name, value, default)
        return default


def task_memory_mb(timeout: float = 2.0) -> int | None:
    """The ECS task's memory in MiB from the task metadata endpoint, or None
    outside ECS or when it cannot be read."""
    base = os.environ.get('ECS_CONTAINER_METADATA_URI_V4', '').strip()
    if not base:
        return None
    try:
        with urllib.request.urlopen(f'{base}/task', timeout=timeout) as response:
            task = json.load(response)
        memory = int(task['Limits']['Memory'])
    except Exception as error:  # metadata is optional; never stop the server for it
        logger.warning('Could not read the task memory from ECS metadata: %s', error)
        return None
    return memory if memory > 0 else None


def worker_memory_limit_mb(workers: int) -> int:
    """Memory per worker that triggers a restart, or 0 for no restarts."""
    if workers < 2:
        return 0  # the parent process only restarts workers when there are 2 or more
    configured = os.environ.get('WORKER_MAX_MEMORY_MB', '').strip()
    if configured:
        try:
            limit = int(float(configured))
        except ValueError:
            logger.warning('WORKER_MAX_MEMORY_MB=%r is not a number; worker restarts are off', configured)
            return 0
    else:
        task_mb = task_memory_mb()
        if task_mb is None:
            return 0
        limit = int(task_mb * TASK_MEMORY_SHARE / workers)
    if limit <= 0:
        return 0
    if limit < SMALLEST_LIMIT_MB:
        logger.warning(
            'Worker memory limit %d MB is below %d MB; worker restarts are off (use fewer workers or more memory)',
            limit,
            SMALLEST_LIMIT_MB,
        )
        return 0
    return limit


def rss_mb() -> float | None:
    """This process's resident memory in MB (Linux), or None if unknown."""
    try:
        with open('/proc/self/statm') as statm:
            resident_pages = int(statm.read().split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return resident_pages * os.sysconf('SC_PAGE_SIZE') / (1024 * 1024)


def claim_recycle_turn(lock_path: str, cooldown_seconds: float, now: float | None = None) -> bool:
    """True if this worker may restart now: no other worker in the container
    is restarting and none restarted in the last cooldown_seconds. On True the
    lock stays held until this process exits."""
    now = time.time() if now is None else now
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return True  # cannot coordinate; restarting is still better than running out of memory
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False  # another worker is restarting
    try:
        previous = float(os.pread(fd, 64, 0).decode() or 0)
    except (OSError, ValueError):
        previous = 0.0
    if now - previous < cooldown_seconds:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
        return False
    stamp = f'{now:.3f}'.encode()
    os.ftruncate(fd, 0)
    os.pwrite(fd, stamp, 0)
    return True  # fd deliberately left open: the lock is released when this process exits


def _watch_memory(server: uvicorn.Server, options: RecycleOptions) -> None:
    started = time.monotonic()
    while not server.should_exit:
        # jitter so the workers of one container do not check in step
        time.sleep(options.check_seconds * random.uniform(0.8, 1.2))
        if time.monotonic() - started < options.min_uptime_seconds:
            continue
        rss = rss_mb()
        if rss is None or rss < options.limit_mb:
            continue
        if not claim_recycle_turn(options.lock_path, options.cooldown_seconds):
            continue
        logger.warning(
            'Worker memory %.0f MB is over the %d MB limit: restarting this worker [%d] after its open requests finish',
            rss,
            options.limit_mb,
            os.getpid(),
        )
        server.should_exit = True  # Uvicorn's own graceful shutdown; the parent starts a new worker
        return


def _serve_worker(options: RecycleOptions, config: uvicorn.Config, sockets=None, *, metric_sender=None) -> None:
    """Runs in each worker process (Multiprocess target)."""
    from config.load_metric import install_sender
    install_sender(metric_sender)
    server = uvicorn.Server(config)
    if not options.limit_mb:
        server.run(sockets=sockets)
        return
    threading.Thread(
        target=_watch_memory,
        args=(server, options),
        name='worker-memory-watch',
        daemon=True,
    ).start()
    server.run(sockets=sockets)


class PatientMultiprocess(Multiprocess):
    """Uvicorn's supervisor, but with a start-up grace period and a longer
    ping timeout before a worker is treated as hung (Uvicorn 0.34)."""

    def __init__(self, config, target, sockets, boot_grace_seconds: float, ping_timeout_seconds: float):
        super().__init__(config, target, sockets)
        self.boot_grace_seconds = boot_grace_seconds
        self.ping_timeout_seconds = ping_timeout_seconds

    def _healthy(self, process, now: float | None = None) -> bool:
        if not process.process.is_alive():
            return False  # exited: replace it straight away
        now = time.monotonic() if now is None else now
        first_seen = getattr(process, '_lms_first_seen', None)
        if first_seen is None:
            first_seen = process._lms_first_seen = now  # checked every 0.5 s, so ~ its start time
        if now - first_seen < self.boot_grace_seconds:
            return True  # still starting up: don't ping yet
        return process.ping(self.ping_timeout_seconds)

    def keep_subprocess_alive(self) -> None:
        if self.should_exit.is_set():
            return
        for idx, process in enumerate(self.processes):
            if self._healthy(process):
                continue
            process.kill()  # exited or hung
            process.join()
            if self.should_exit.is_set():
                return
            logger.info(f'Child process [{process.pid}] died')
            process = Process(self.config, self.target, self.sockets)
            process.start()
            self.processes[idx] = process


def main(app: str = APP) -> None:
    # When this container's server started; every worker, including ones
    # started later to replace a restarted worker, inherits it. config/health.py
    # uses it to hold back traffic while a new task is still starting up.
    os.environ.setdefault(SERVER_STARTED_ENV, f'{time.time():.3f}')
    workers = max(1, int(_env_number('WEB_CONCURRENCY', 1)))
    port = int(_env_number('PORT', 8000))
    settings = {
        'host': '0.0.0.0',
        'port': port,
        'workers': workers,
        'proxy_headers': True,
        'forwarded_allow_ips': '*',
        'lifespan': 'off',
    }
    if workers < 2:
        uvicorn.run(app, **settings)
        return

    limit_mb = worker_memory_limit_mb(workers)
    options = RecycleOptions(
        limit_mb=limit_mb,
        check_seconds=max(1.0, _env_number('WORKER_MEMORY_CHECK_SECONDS', 15)),
        min_uptime_seconds=max(0.0, _env_number('WORKER_MIN_UPTIME_SECONDS', 300)),
        cooldown_seconds=max(0.0, _env_number('WORKER_RECYCLE_COOLDOWN_SECONDS', 60)),
        lock_path=os.path.join(tempfile.gettempdir(), f'lms-worker-recycle-{port}.lock'),
    )
    graceful = _env_number('WORKER_GRACEFUL_SHUTDOWN_SECONDS', 120)
    config = uvicorn.Config(app, timeout_graceful_shutdown=int(graceful) if graceful > 0 else None, **settings)
    if limit_mb:
        logger.info(
            'Worker memory limit %d MB (%d workers): a worker over it restarts after its open requests finish',
            limit_mb,
            workers,
        )
    # Same as uvicorn.run() with workers > 1, but each worker also watches its
    # memory (if a limit is set), and new workers get time to start up
    sock = config.bind_socket()
    from config.load_metric import task_collector
    with task_collector() as sender:
        PatientMultiprocess(
            config,
            target=functools.partial(_serve_worker, options, config, metric_sender=sender),
            sockets=[sock],
            boot_grace_seconds=max(0.0, _env_number('WORKER_BOOT_GRACE_SECONDS', 180)),
            ping_timeout_seconds=max(1.0, _env_number('WORKER_PING_TIMEOUT_SECONDS', 30)),
        ).run()


if __name__ == '__main__':
    # Run main() from the importable module, not __main__, so the worker
    # function is pickled as config.serve._serve_worker for the worker processes
    from importlib import import_module

    import_module('config.serve').main()
