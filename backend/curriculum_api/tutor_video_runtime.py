"""Bound the lifetime of a disposable CPU task, including blocked native I/O."""
from contextlib import contextmanager
import os
import threading
import time
from urllib.parse import urlsplit

MAX_TASK_SECONDS = 6 * 3600
MAX_IDLE_SECONDS = 10 * 60


@contextmanager
def watchdog(*, stop=os._exit, tick=15):
    started = time.monotonic()
    progress = [started]
    done = threading.Event()

    def monitor():
        while not done.wait(tick):
            now = time.monotonic()
            if now - started > MAX_TASK_SECONDS or now - progress[0] > MAX_IDLE_SECONDS:
                # Exit the whole disposable container: a blocked FFmpeg pipe or
                # HTTP call cannot keep accruing CPU charges indefinitely.
                stop(124)
                return

    thread = threading.Thread(target=monitor, name='tutor-video-deadline', daemon=True)
    thread.start()
    try:
        yield lambda: progress.__setitem__(0, time.monotonic())
    finally:
        done.set()
        thread.join(timeout=tick + 1)


def own_task_arn(scope):
    endpoint = os.environ.get('ECS_CONTAINER_METADATA_URI_V4', '')
    if not endpoint:
        return ''  # Local regression runner, outside ECS.
    parsed = urlsplit(endpoint)
    if parsed.scheme != 'http' or parsed.hostname != '169.254.170.2' or parsed.port not in (None, 80):
        raise ValueError('Unexpected ECS metadata endpoint')
    import requests
    with requests.Session() as session:
        session.trust_env = False
        response = session.get(endpoint.rstrip('/') + '/task', timeout=(3, 5), allow_redirects=False)
        response.raise_for_status()
        data = response.json()
    expected = scope['task_definition'].split(':task-definition/', 1)[-1]
    if data.get('Family') + ':' + str(data.get('Revision')) != expected:
        raise ValueError('The CPU task definition differs from its job')
    arn = data.get('TaskARN', '')
    prefix = scope['task_definition'].split(':task-definition/', 1)[0] + ':task/'
    if not arn.startswith(prefix):
        raise ValueError('The CPU task belongs to another account or region')
    return arn
