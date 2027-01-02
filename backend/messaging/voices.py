"""Voice messages.

Browsers and phones record in different formats, and some cannot play the
others'. Each recording is therefore converted to one that all of them play
(AAC in an .m4a file). Nothing else in the uploaded file is kept, so, as with
pictures, no virus scan is needed. Files are stored with the pictures.
"""
import logging
import re
import subprocess
import tempfile
import uuid
from pathlib import Path

from azure.core.exceptions import AzureError, ResourceNotFoundError
from django.db import DatabaseError
from django.http import HttpResponse

from . import images
from .members import AccessError
from .models import Message

logger = logging.getLogger(__name__)

MAX_SECONDS = 5 * 60
GRACE_SECONDS = 5  # a recorder stops a moment after it is told to
MAX_BYTES = 10 * 1024 * 1024
CONVERT_TIMEOUT = 30


def read(upload):
    if not 0 < upload.size <= MAX_BYTES:
        raise AccessError(f'A voice message must be no larger than {MAX_BYTES // 1024 ** 2} MB.', 400)
    return upload.read()


def _convert(content):
    """The recording as .m4a, and its length in seconds."""
    import imageio_ffmpeg  # only here, so the rest of the chat works where it is not installed
    with tempfile.TemporaryDirectory(prefix='chat-voice-') as folder:
        source, target = Path(folder, 'in'), Path(folder, 'out.m4a')
        source.write_bytes(content)
        try:
            done = subprocess.run([
                imageio_ffmpeg.get_ffmpeg_exe(), '-nostdin', '-v', 'error',
                # Only the formats that recorders produce, and nothing outside this file.
                '-protocol_whitelist', 'file', '-format_whitelist', 'matroska,webm,mov,mp4,m4a,ogg',
                '-codec_whitelist', 'opus,libopus,aac,vorbis,libvorbis', '-threads', '1', '-i', str(source),
                '-map', '0:a:0', '-map_metadata', '-1', '-map_chapters', '-1', '-t', str(MAX_SECONDS + GRACE_SECONDS + 1),
                '-ac', '1', '-ar', '44100', '-c:a', 'aac', '-b:a', '48k', '-threads', '1', '-movflags', '+faststart',
                '-progress', 'pipe:1', str(target)], capture_output=True, timeout=CONVERT_TIMEOUT, check=False)
        except subprocess.TimeoutExpired as exc:
            raise AccessError('This voice message could not be read.', 400) from exc
        # The length of what was written: a recorder's own header often has none.
        lengths = re.findall(rb'^out_time_us=(\d+)', done.stdout, re.MULTILINE)
        seconds = int(lengths[-1]) / 1_000_000 if lengths else 0
        if done.returncode or not seconds or not target.is_file():
            raise AccessError('This voice message could not be read.', 400)
        if seconds > MAX_SECONDS + GRACE_SECONDS:
            raise AccessError(f'A voice message can be up to {MAX_SECONDS // 60} minutes long.', 400)
        return target.read_bytes(), min(MAX_SECONDS, max(1, round(seconds)))


def _name(thread_id, voice_id):
    return f'{thread_id}/{voice_id}.m4a'


def store(thread_id, content):
    """Save the converted recording. Returns the fields for the message about to be created."""
    if not images.evidence_storage.azure_configured():
        raise AccessError('Voice messages cannot be sent at the moment.', 503)
    try:
        converted, seconds = _convert(content)
        voice = {'voice_id': uuid.uuid4(), 'voice_seconds': seconds, 'voice_digest': images.digest(content)}
        images._save(_name(thread_id, voice['voice_id']), converted)
    except (AzureError, OSError, ImportError, RuntimeError) as exc:  # the last two: the converter is not installed
        logger.exception('A voice message could not be stored.')
        raise AccessError('Voice messages cannot be sent at the moment. Please try again.', 503) from exc
    return voice


def discard(thread_id, voice):
    """Remove a stored recording whose message was not saved."""
    try:
        if Message.objects.filter(thread_id=thread_id, voice_id=voice['voice_id']).exists():
            return
        images._remove(_name(thread_id, voice['voice_id']))
    except ResourceNotFoundError:
        pass
    except (DatabaseError, AzureError, OSError):
        logger.warning('An unused voice message could not be removed.')


def describe(message):
    return {'seconds': message.voice_seconds} if message.voice_id else None


def respond(message, cache):
    try:
        content = images._load(_name(message.thread_id, message.voice_id))
    except (AzureError, OSError) as exc:
        logger.warning('A voice message could not be loaded.')
        raise AccessError('This voice message cannot be loaded at the moment.', 503) from exc
    response = HttpResponse(content, content_type='audio/mp4')
    response['X-Content-Type-Options'] = 'nosniff'
    if cache:
        response['Cache-Control'] = 'private, max-age=86400, immutable'
    return response
