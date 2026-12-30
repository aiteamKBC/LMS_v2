"""On-demand New Era excerpts. FFmpeg sees only a short-lived loopback input."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time

from coach_api import recordings_transport

from . import media
from .core import Blocked, require
from .encoding import probe, run


MAX_OUTPUT = 48 * 1024**2
_slots = threading.BoundedSemaphore(2)


@contextmanager
def seekable_source(base, recording_id):
    """Relay bounded Graph ranges without putting Microsoft credentials in argv."""
    path = '/' + secrets.token_urlsafe(32)
    deadline = time.monotonic() + 100
    with recordings_transport.open_source(base, recording_id, 'bytes=0-63') as response:
        size = recordings_transport.CONTENT_RANGE.fullmatch(response.headers.get('Content-Range', ''))
        require(response.status == 206 and size and size.groups()[:2] == ('0', '63'),
                'range_unverified')
        size = int(size[3])
        require(64 < size <= media.LIMIT and response.read(64)[4:8] == b'ftyp', 'invalid_media')
        revision = response.headers.get('ETag') or response.headers.get('Last-Modified')
    failures = []
    finished = threading.Event()

    class Input(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            # Never write temporary input URLs or media details to access logs.
            return

        def do_GET(self):
            if self.path != path or self.client_address[0] != '127.0.0.1':
                self.send_error(404)
                return
            try:
                header = self.headers.get('Range')
                first, last = media.interval(header, size)
                self.send_response(206 if header else 200)
                self.send_header('Accept-Ranges', 'bytes')
                self.send_header('Content-Type', 'video/mp4')
                self.send_header('Content-Length', str(last - first + 1))
                if header:
                    self.send_header('Content-Range', f'bytes {first}-{last}/{size}')
                self.end_headers()
                while first <= last and not finished.is_set():
                    require(time.monotonic() < deadline, 'clip_timeout', 503)
                    final = min(first + 4 * 1024**2 - 1, last)
                    source = recordings_transport.open_source(
                        base, recording_id, f'bytes={first}-{final}', revision)
                    with source:
                        require(source.status == 206 and
                                source.headers.get('Content-Range') == f'bytes {first}-{final}/{size}',
                                'range_unverified')
                        require((source.headers.get('ETag') or source.headers.get('Last-Modified')) == revision,
                                'source_changed')
                        while first <= final and not finished.is_set():
                            chunk = source.read(min(65536, final - first + 1))
                            require(chunk, 'invalid_media')
                            try:
                                self.wfile.write(chunk)
                            except (ConnectionError, TimeoutError):
                                return  # FFmpeg has sought or finished.
                            first += len(chunk)
            except Blocked as exc:
                failures.append(exc)
            except Exception:
                failures.append(Blocked('source_unavailable', 503))

    # FFmpeg opens the next range before closing the previous connection.
    # A serial server can deadlock waiting for the old socket to drain.
    with ThreadingHTTPServer(('127.0.0.1', 0), Input) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}{path}'
        finally:
            finished.set()
            server.shutdown()
            worker.join()
            if failures:
                raise failures[0]


def render(base, recording_id, start, end):
    """Produce one bounded, re-encoded MP4. Never fall back to the full recording."""
    require(0 <= start < end and end - start <= 45000, 'invalid_timing')
    require(_slots.acquire(blocking=False), 'clip_busy', 503)
    try:
        with tempfile.TemporaryDirectory(prefix='qh-clip-') as folder:
            output = Path(folder) / 'moment.mp4'
            with seekable_source(base, recording_id) as url:
                run('ffmpeg', [
                    '-nostdin', '-protocol_whitelist', 'http,tcp', '-f', 'mov',
                    '-ss', start/1000, '-i', url, '-t', (end-start)/1000,
                    '-map', '0:v:0', '-map', '0:a:0', '-map_metadata', '-1', '-map_chapters', '-1',
                    '-c:v', 'libx264', '-preset', 'veryfast', '-threads', 2, '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-movflags', '+faststart', '-fs', MAX_OUTPUT, output,
                ], timeout=100)
            require(0 < output.stat().st_size <= MAX_OUTPUT, 'invalid_media')
            require(abs(probe(output, True) - (end-start)) <= 250, 'invalid_duration')
            return output.read_bytes()
    except (OSError, subprocess.SubprocessError) as exc:
        raise Blocked('clip_failed', 503) from exc
    finally:
        _slots.release()
