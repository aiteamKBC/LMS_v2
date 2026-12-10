"""Catalogue artwork (module and Free Course covers) as small, immutable files.

Every cover, whatever arrives, is stored the same way:

* decoded with Pillow, so only a real raster image is accepted (no SVG: it can
  carry script), and capped in bytes and pixels so a decompression bomb is
  refused before it is expanded;
* turned upright (EXIF orientation) and re-encoded, which also drops EXIF/GPS
  metadata a phone photo carries;
* written as WebP at the widths cards and heroes need (``COVER_WIDTHS``),
  never upscaled past the original;
* named by the SHA-256 of the original bytes. The same picture uploaded twice is
  one set of objects, and a name never points at different bytes, so the
  objects are stored with ``Cache-Control: public, max-age=31536000, immutable``.

The bytes go through ``upload_storage`` -- the S3 bucket in S3 mode (key
``<account>/<AZURE_CURRICULUM_CONTAINER>/media/images/covers/...``), Azure or
local disk otherwise. The column keeps the URL of the ``DEFAULT_WIDTH`` copy:

* ``PUBLIC_MEDIA_BASE_URL`` set (the CloudFront origin that serves
  ``/media/images/*`` from that prefix): ``<base>/media/images/covers/<id>-800.webp``,
  so a cover never passes through Django;
* unset: the existing ``/curriculum_api/curriculum/uploads/media/images/...``
  route, which streams the same object.

The sibling widths share the name with ``-<width>`` swapped, which is how the
frontend builds a ``srcset`` (see ``coverSrcSet`` in the frontend).
"""
from __future__ import annotations

import hashlib
import io
import re

from django.conf import settings
from django.core.files.base import ContentFile

from curriculum_api.catalogue.infrastructure import upload_storage
from curriculum_api.catalogue.infrastructure.upload_paths import COMPONENT_UPLOAD_ROOT

#: Widths written for every cover; the column points at DEFAULT_WIDTH.
COVER_WIDTHS = (400, 800, 1600)
DEFAULT_WIDTH = 800
WEBP_QUALITY = 82
#: The builder caps a picked file at about this; anything bigger is refused.
MAX_SOURCE_BYTES = 20 * 1024 * 1024
#: ~40 megapixels: far beyond any cover, well below a decompression bomb.
MAX_SOURCE_PIXELS = 40_000_000
ACCEPTED_FORMATS = {'JPEG', 'MPO', 'PNG', 'GIF', 'WEBP', 'AVIF', 'BMP'}
IMAGE_PREFIX = 'media/images'
COVER_FOLDER = f'{IMAGE_PREFIX}/covers'
CACHE_CONTROL = 'public, max-age=31536000, immutable'
CONTENT_TYPE = 'image/webp'
#: A cover already stored by this module, in either URL shape.
STORED_COVER_PATH = re.compile(rf'(?:^|/){re.escape(COVER_FOLDER)}/[0-9a-f]{{32}}-\d+\.webp(?:$|\?)')


class ImageRejected(ValueError):
    """The bytes are not a raster image this pipeline accepts."""


def is_stored_cover(url) -> bool:
    return bool(STORED_COVER_PATH.search(str(url or '')))


def cover_blob_name(digest, width) -> str:
    return f'{COVER_FOLDER}/{digest}-{int(width)}.webp'


def public_url(blob_name) -> str:
    base = (getattr(settings, 'PUBLIC_MEDIA_BASE_URL', '') or '').strip().rstrip('/')
    if base:
        return f'{base}/{blob_name}'
    return upload_storage.upload_url(f'{COMPONENT_UPLOAD_ROOT}/{blob_name}')


def cover_variants(raw):
    """``(digest, {width: webp_bytes})`` for one source image, or ImageRejected."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not raw:
        raise ImageRejected('The image is empty.')
    if len(raw) > MAX_SOURCE_BYTES:
        raise ImageRejected('The image is larger than 20 MB.')
    previous_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_SOURCE_PIXELS
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format not in ACCEPTED_FORMATS:
                raise ImageRejected(f'{probe.format or "This"} images are not accepted.')
            if probe.width * probe.height > MAX_SOURCE_PIXELS:
                raise ImageRejected('The image has too many pixels.')
            probe.verify()
        with Image.open(io.BytesIO(raw)) as source:
            source.seek(0)  # an animated GIF/WebP keeps its first frame
            image = ImageOps.exif_transpose(source)
            has_alpha = image.mode in ('RGBA', 'LA', 'PA') or (
                image.mode == 'P' and 'transparency' in image.info
            )
            image = image.convert('RGBA' if has_alpha else 'RGB')
    except ImageRejected:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as error:
        raise ImageRejected('The image could not be read.') from error
    finally:
        Image.MAX_IMAGE_PIXELS = previous_limit

    variants = {}
    for width in COVER_WIDTHS:
        target = min(width, image.width)
        if target == image.width:
            sized = image
        else:
            height = max(1, round(image.height * target / image.width))
            sized = image.resize((target, height), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        sized.save(buffer, 'WEBP', quality=WEBP_QUALITY, method=6)
        variants[width] = buffer.getvalue()
    return hashlib.sha256(raw).hexdigest()[:32], variants


def store_cover(raw, *, variants=None) -> str:
    """Store every width of one cover and return the URL the column keeps.

    Objects that already exist (the same picture, uploaded before) are not
    written again: the name is the content, so the stored bytes are the same.
    """
    digest, variants = variants or cover_variants(raw)
    for width, data in variants.items():
        relative_path = f'{COMPONENT_UPLOAD_ROOT}/{cover_blob_name(digest, width)}'
        if upload_storage.exists(relative_path):
            continue
        upload_storage.store(ContentFile(data), relative_path, CONTENT_TYPE, cache_control=CACHE_CONTROL)
    return public_url(cover_blob_name(digest, DEFAULT_WIDTH))
