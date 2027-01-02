"""Pictures in chat messages.

Each one is decoded and saved again as a new JPEG, so nothing hidden in the
uploaded file, nor where it was taken, is kept. That is why pictures need no
virus scan and other files would.

The database holds only their sizes. The pictures are in the LMS file storage
(config/blob_storage.py), named by conversation, and are only served by the API
after it has checked who is asking.
"""
import hashlib
import logging
from io import BytesIO
from pathlib import PurePosixPath

from azure.core.exceptions import AzureError, ResourceExistsError, ResourceNotFoundError
from django.conf import settings
from django.db import DatabaseError
from django.http import HttpResponse
from PIL import Image, ImageOps

from learner_api import evidence_storage

from .members import AccessError
from .models import Attachment

logger = logging.getLogger(__name__)

CONTENT_TYPES = {
    '.jpg': 'image/jpeg', '.m4a': 'audio/mp4', '.pdf': 'application/pdf',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
}
MAX_IMAGES = 5
MAX_BYTES = 10 * 1024 * 1024
LARGE, SMALL = 2048, 640  # longest side
# A JPEG is decoded at a reduced size. The others need memory for every pixel.
MAX_PIXELS = {'JPEG': 60_000_000, 'MPO': 60_000_000, 'PNG': 25_000_000, 'WEBP': 25_000_000}


def digest(content):
    return hashlib.sha256(content).hexdigest()


def read(uploads):
    if len(uploads) > MAX_IMAGES:
        raise AccessError(f'Send up to {MAX_IMAGES} pictures in one message.', 400)
    if any(not 0 < upload.size <= MAX_BYTES for upload in uploads):
        raise AccessError(f'Each picture must be no larger than {MAX_BYTES // 1024 ** 2} MB.', 400)
    return [upload.read() for upload in uploads]


def _jpeg(picture):
    output = BytesIO()
    picture.save(output, format='JPEG', quality=85, optimize=True)
    return output.getvalue()


def _redraw(content):
    try:
        with Image.open(BytesIO(content), formats=('JPEG', 'PNG', 'WEBP')) as original:
            if original.width * original.height > MAX_PIXELS[original.format]:
                raise AccessError('This picture has too many pixels. Send a smaller one.', 400)
            original.draft('RGB', (LARGE, LARGE))
            picture = ImageOps.exif_transpose(original)
            picture.thumbnail((LARGE, LARGE), Image.Resampling.LANCZOS)
            picture = picture.convert('RGBA')
            # A new canvas: comments and location stay behind with the original.
            clean = Image.new('RGB', picture.size, 'white')
            clean.paste(picture, mask=picture.getchannel('A'))
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise AccessError('This picture could not be read. Send a JPG, PNG or WebP picture.', 400) from exc
    small = clean.copy()
    small.thumbnail((SMALL, SMALL), Image.Resampling.LANCZOS)
    return clean.size, _jpeg(clean), _jpeg(small)


def _name(thread_id, image_id, small):
    return f'{thread_id}/{image_id}{"-small" if small else ""}.jpg'


def _save(name, content):
    container = settings.AZURE_CHAT_IMAGES_CONTAINER

    def upload():
        evidence_storage.upload_blob(BytesIO(content), container, name, CONTENT_TYPES[PurePosixPath(name).suffix], overwrite=False, retry_total=1)
    try:
        upload()
    except ResourceNotFoundError:  # Azure only, the first time
        try:
            evidence_storage._service_client().get_container_client(container).create_container()
        except ResourceExistsError:
            pass
        upload()


def _load(name):
    return evidence_storage.download_blob_bytes(settings.AZURE_CHAT_IMAGES_CONTAINER, name)


def _remove(name):
    evidence_storage.delete_blob(settings.AZURE_CHAT_IMAGES_CONTAINER, name)


def store(thread_id, contents):
    """Save new copies. Returns them unsaved, for the message about to be created."""
    if not evidence_storage.azure_configured():
        raise AccessError('Pictures cannot be sent at the moment.', 503)
    drawn = [_redraw(content) for content in contents]  # all of them, before anything is stored
    images = []
    try:
        for position, (content, ((width, height), large, small)) in enumerate(zip(contents, drawn)):
            image = Attachment(position=position, width=width, height=height, digest=digest(content))
            images.append(image)
            _save(_name(thread_id, image.pk, False), large)
            _save(_name(thread_id, image.pk, True), small)
    except (AzureError, OSError) as exc:
        logger.exception('Chat pictures could not be stored.')
        discard(thread_id, images)
        raise AccessError('Pictures cannot be sent at the moment. Please try again.', 503) from exc
    return images


def discard(thread_id, images):
    """Remove stored copies whose message was not saved."""
    try:
        kept = set(Attachment.objects.filter(pk__in=[image.pk for image in images]).values_list('pk', flat=True))
    except DatabaseError:
        return  # not known: an unused file is better than a message without its picture
    for image in images:
        for small in (False, True):
            if image.pk not in kept:
                try:
                    _remove(_name(thread_id, image.pk, small))
                except ResourceNotFoundError:
                    pass
                except (AzureError, OSError):
                    logger.warning('An unused chat picture could not be removed.')


def for_messages(messages):
    """What a client needs to show each message's pictures, by message id."""
    result = {}
    ids = [message.pk for message in messages if message.image_count]
    if ids:
        for image in Attachment.objects.filter(message_id__in=ids).order_by('message_id', 'position'):
            result.setdefault(image.message_id, []).append(
                {'id': str(image.pk), 'width': image.width, 'height': image.height})
    return result


def respond(image, small, cache):
    try:
        content = _load(_name(image.message.thread_id, image.pk, small))
    except (AzureError, OSError) as exc:
        logger.warning('A chat picture could not be loaded.')
        raise AccessError('This picture cannot be loaded at the moment.', 503) from exc
    response = HttpResponse(content, content_type='image/jpeg')
    response['X-Content-Type-Options'] = 'nosniff'
    if cache:  # a picture never changes, so one device need not ask for it again and again
        response['Cache-Control'] = 'private, max-age=86400, immutable'
    return response
