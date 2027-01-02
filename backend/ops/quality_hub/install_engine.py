"""Build-time CPU dependencies for the isolated Quality Hub Linux worker.

Default and --check are offline and read-only. --install is only for image builds
or provisioning as the service user. No Django initialization or cloud keys.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
from urllib.request import HTTPRedirectHandler, build_opener
import venv

MODEL = 'Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
MODEL_SHA = '3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597'
MODEL_SIZE = 2497281120
MODEL_URL = ('https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/'
             'resolve/a06e946bb6b655725eafa393f4a9745d460374c9/' + MODEL)
WHEEL = 'llama_cpp_python-0.3.38-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl'
WHEEL_SHA = '9a27213ff2b65614f3a25d87cf1721829588ed475650e84ded16a8dedb033426'
WHEEL_URL = 'https://github.com/abetlen/llama-cpp-python/releases/download/v0.3.38/' + WHEEL
DEPS = {'numpy': '2.3.5', 'diskcache': '5.6.3', 'Jinja2': '3.1.6',
        'typing-extensions': '4.15.0', 'MarkupSafe': '3.0.3'}
MARK = 'KBC Quality Hub CPU v1'
PROBE = """
import importlib.metadata as md, sys
import numpy, diskcache, jinja2, typing_extensions, markupsafe, llama_cpp
if any(md.version(item.split('==')[0]) != item.split('==')[1] for item in sys.argv[1:]):
    raise SystemExit(1)
"""


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def verify(path, digest, size=None):
    require(path.is_file() and not path.is_symlink(), 'Required file missing or symlinked.')
    length = path.stat().st_size
    require(length == size if size else 0 < length <= 128 * 1024**2, 'Unexpected artifact size.')
    with path.open('rb') as reader:
        require(hashlib.file_digest(reader, 'sha256').hexdigest() == digest,
                'SHA-256 mismatch. Refusing to use or overwrite the file.')


class SecureRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require(newurl.startswith('https://'), 'HTTPS required for all redirects.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(path, url, digest, size=None):
    if path.exists() or path.is_symlink():
        verify(path, digest, size)
        return
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        part = Path(tmp) / 'incoming'
        with build_opener(SecureRedirect()).open(url, timeout=150) as response, part.open('xb') as out:
            while block := response.read(4 * 1024**2):
                require(out.tell() + len(block) <= (size or 128 * 1024**2), 'Download too large.')
                out.write(block)
        verify(part, digest, size)
        os.link(part, path)  # Atomic, refuses to replace a file.


def media_tools():
    def read(name, option):
        binary = shutil.which(name)
        require(binary and os.path.isabs(binary), f'{name} is required on PATH.')
        return subprocess.check_output([binary, '-hide_banner', option], stderr=subprocess.STDOUT,
                                       timeout=30, text=True)
    read('ffprobe', '-version')
    for flag, features in (('-encoders', ['libx264', 'aac']),
                           ('-filters', ['silencedetect', 'asetpts', 'scale', 'gblur', 'setsar'])):
        listing = read('ffmpeg', flag)
        provided = {parts[1] for line in listing.splitlines() if len(parts := line.split()) > 1}
        require(provided.issuperset(features), f'FFmpeg missing {sorted(set(features) - provided)}.')


def prepare(install=False):
    require(sys.platform == 'linux' and platform.machine() == 'x86_64' and
            sys.implementation.name == 'cpython' and (3, 11) <= sys.version_info[:2] <= (3, 14),
            'Use a Linux x86_64 CPU worker with CPython 3.11–3.14.')
    require(os.geteuid() != 0, 'Run as the unprivileged service user.')
    media_tools()
    home = Path.home() / '.local/share/KBC/QualityHubLocalAI/v1'
    require(home.is_absolute() and home.resolve() == home, 'Use a direct absolute runtime path.')
    marker = home / '.kbc-local-v1'
    if install:
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not marker.exists():
            require(not any(home.iterdir()), 'Unrecognized engine directory.')
            with marker.open('x', encoding='ascii') as out:
                out.write(MARK + '\n')
    require(home.is_dir() and not home.stat().st_mode & 0o077 and
            home.stat().st_uid == os.geteuid(), 'Private engine directory required.')
    require(marker.is_file() and not marker.is_symlink() and
            marker.read_text(encoding='ascii').strip() == MARK, 'Missing engine marker.')
    py = home / 'bin/python'
    if install and not py.exists():
        venv.EnvBuilder(with_pip=True).create(home)
    require((home / 'pyvenv.cfg').is_file() and py.is_file(), 'Incomplete engine environment.')
    deps = [f'{name}=={version}' for name, version in DEPS.items()]

    def engine_ready():
        return subprocess.run([str(py), '-I', '-B', '-c', PROBE, *deps, 'llama-cpp-python==0.3.38'],
                              capture_output=True, timeout=90, cwd=home).returncode == 0

    if not engine_ready():
        require(install, 'CPU dependencies unavailable or mismatched.')
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            wheel = Path(tmp) / WHEEL
            download(wheel, WHEEL_URL, WHEEL_SHA)
            subprocess.run([str(py), '-I', '-m', 'pip', '--isolated', 'install', '--index-url',
                            'https://pypi.org/simple', '--disable-pip-version-check', '--no-cache-dir',
                            '--only-binary=:all:', '--no-deps', *deps, str(wheel)], check=True, cwd=home)
        require(engine_ready(), 'CPU dependencies did not pass their import test.')
    if install:
        download(home / MODEL, MODEL_URL, MODEL_SHA, MODEL_SIZE)
    else:
        verify(home / MODEL, MODEL_SHA, MODEL_SIZE)
    print('Qwen3-4B SHA-256, llama.cpp Python CPU bindings and FFmpeg tools verified.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument('--install', action='store_true', help='Provision the image as the worker user.')
    options.add_argument('--check', action='store_true', help='Offline verification only (default).')
    os.umask(0o077)
    try:
        prepare(parser.parse_args().install)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, subprocess.SubprocessError):
        raise SystemExit('Runtime setup failed. Check OS packages, disk space and build network.') from None
