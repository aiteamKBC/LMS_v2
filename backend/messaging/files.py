"""Documents in chat messages: PDF and current Word, Excel and PowerPoint files.

Unlike pictures and voice messages these are kept as they were sent, so a file
can carry something harmful. Anything able to run by itself is refused here, and
files are only ever downloaded, never opened inside the site. That is not a
virus scan: MESSAGING_FILES_ENABLED stays off on the real site until there is one.
Files are stored with the pictures.
"""
import logging
import re
import unicodedata
import uuid
import zipfile
import zlib
from io import BytesIO
from pathlib import PurePosixPath
from urllib.parse import quote

from azure.core.exceptions import AzureError, ResourceNotFoundError
from django.conf import settings
from django.db import DatabaseError
from django.http import HttpResponse

from . import images
from .members import AccessError
from .models import Message

logger = logging.getLogger(__name__)

MAX_BYTES = 20 * 1024 * 1024
MAX_NAME = 150
MAX_PARTS, MAX_PART_BYTES = 10_000, 2 * 1024 * 1024  # of the parts read here, once unpacked
# The part that makes an Office file what its name says it is.
OFFICE = {'.docx': 'word/document.xml', '.xlsx': 'xl/workbook.xml', '.pptx': 'ppt/presentation.xml'}
# Macros, ActiveX controls and packaged programs.
ACTIVE_PART = re.compile(r'vbaproject|vbadata|/activex/|/macrosheets/|oleobject|\.(bin|exe|dll|js|vbs|ps1|bat|cmd|scr|lnk|hta)$')
HARMLESS_BIN = re.compile(r'/printersettings/[^/]+\.bin$')
REFUSED = 'This file could not be read. Send a PDF, Word (.docx), Excel (.xlsx) or PowerPoint (.pptx) file.'
ACTIVE = 'This file contains macros or other active content, so it cannot be sent.'


def read(upload):
    if not 0 < upload.size <= MAX_BYTES:
        raise AccessError(f'A file must be no larger than {MAX_BYTES // 1024 ** 2} MB.', 400)
    return upload.read()


def _clean_name(name):
    """Without hidden characters, which can make one kind of file look like another."""
    name = ''.join(c for c in name.replace('\\', '/').rsplit('/', 1)[-1] if unicodedata.category(c)[0] != 'C')
    path = PurePosixPath(' '.join(name.split()))
    suffix = path.suffix.lower()
    if suffix != '.pdf' and suffix not in OFFICE:
        raise AccessError(REFUSED, 400)
    return path.stem[:MAX_NAME - len(suffix)] + suffix, suffix


def _part(archive, name):
    with archive.open(name) as part:
        content = part.read(MAX_PART_BYTES + 1)
    if len(content) > MAX_PART_BYTES:
        raise AccessError(REFUSED, 400)
    return content.lower()


def _check(content, suffix):
    if suffix == '.pdf':
        if not content.startswith(b'%PDF-'):
            raise AccessError(REFUSED, 400)
        return
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            names = archive.namelist()
            if len(names) > MAX_PARTS or not {'[Content_Types].xml', OFFICE[suffix]} <= set(names):
                raise AccessError(REFUSED, 400)
            lowered = [f'/{name.lower()}' for name in names]
            if (any(ACTIVE_PART.search(name) and not HARMLESS_BIN.search(name) for name in lowered)
                    or b'macroenabled' in _part(archive, '[Content_Types].xml')):
                raise AccessError(ACTIVE, 400)
            # A template fetched from elsewhere when the document opens can bring macros with it.
            for name in names:
                if name.lower() == 'word/_rels/settings.xml.rels' and b'external' in _part(archive, name):
                    raise AccessError(ACTIVE, 400)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError, EOFError, OSError, ValueError, zlib.error) as exc:
        raise AccessError(REFUSED, 400) from exc


def _name(thread_id, file_id, name):
    return f'{thread_id}/{file_id}{PurePosixPath(name).suffix}'


def store(thread_id, content, name):
    """Save the file. Returns the fields for the message about to be created."""
    if not settings.MESSAGING_FILES_ENABLED or not images.evidence_storage.azure_configured():
        raise AccessError('Files cannot be sent at the moment.', 503)
    name, suffix = _clean_name(name)
    _check(content, suffix)
    file = {'file_id': uuid.uuid4(), 'file_name': name, 'file_size': len(content), 'file_digest': images.digest(content)}
    try:
        images._save(_name(thread_id, file['file_id'], name), content)
    except (AzureError, OSError) as exc:
        logger.exception('A chat file could not be stored.')
        raise AccessError('Files cannot be sent at the moment. Please try again.', 503) from exc
    return file


def discard(thread_id, file):
    """Remove a stored file whose message was not saved."""
    try:
        if Message.objects.filter(thread_id=thread_id, file_id=file['file_id']).exists():
            return
        images._remove(_name(thread_id, file['file_id'], file['file_name']))
    except ResourceNotFoundError:
        pass
    except (DatabaseError, AzureError, OSError):
        logger.warning('An unused chat file could not be removed.')


def describe(message):
    return {'name': message.file_name, 'size': message.file_size} if message.file_id else None


def respond(message):
    try:
        content = images._load(_name(message.thread_id, message.file_id, message.file_name))
    except (AzureError, OSError) as exc:
        logger.warning('A chat file could not be loaded.')
        raise AccessError('This file cannot be loaded at the moment.', 503) from exc
    response = HttpResponse(content, content_type=images.CONTENT_TYPES[PurePosixPath(message.file_name).suffix])
    response['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(message.file_name, safe='')}"
    response['X-Content-Type-Options'] = 'nosniff'
    return response
