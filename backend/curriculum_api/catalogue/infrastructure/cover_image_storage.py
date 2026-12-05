"""Concrete catalogue / infrastructure / cover image storage capabilities extracted from the curriculum entry point.

Existing algorithms and call contracts are preserved; dependencies have explicit owners.
No import of the legacy views module.
"""
from curriculum_api.catalogue.domain.authoring_errors import CoverImageError
from curriculum_api.catalogue.domain.read_contracts import MODULE_COVER_DATA_URI
from curriculum_api.catalogue.domain.values import clean_str
from curriculum_api.catalogue.infrastructure import image_assets
from curriculum_api.catalogue.infrastructure.runtime_config import logger
import base64
import re


def stored_module_cover_image(module_catalogue_id, value):
    """A module cover as a URL, storing the bytes first when it arrives inline.

    The builder's picker reads the chosen file and sends it as a
    ``data:image/...;base64,...`` URL, and that string used to be written
    straight into ``curriculum.modules.cover_image_url`` -- up to 3 MB of base64
    in a column every module list selects. Five modules doing it was 1.52 MB of a
    1.79 MB ``/curriculum/modules/?compact=true`` response, 83% of it, and the
    column is also read whole by the payload build and by My Learning. The
    picture is the same size either way; what changes is that a list of 281
    modules stops carrying it.

    So the bytes go through ``image_assets``: decoded and checked with Pillow,
    re-encoded as WebP at card/hero widths, named by their content and stored
    in object storage (S3 in production) with an immutable cache header. The
    column keeps the URL of the 800px copy -- CloudFront when
    ``PUBLIC_MEDIA_BASE_URL`` is set, the uploads route otherwise.

    Anything that is not an inline value is returned untouched: an https:// URL
    a curator pasted is already a URL, and '' still means "remove the cover".

    A ``data:`` value is never handed back for a column. One that is not a
    base64 image of a known type, does not decode, or cannot be stored raises
    ``CoverImageError`` and the save is refused: no image is kept as base64.
    """
    value = clean_str(value)
    if not value.lower().startswith('data:'):
        return value
    match = MODULE_COVER_DATA_URI.match(value)
    if not match:
        raise CoverImageError('Choose a JPG, PNG, GIF, WebP, AVIF or BMP image.')
    try:
        raw = base64.b64decode(re.sub(r'\s+', '', match.group(2)), validate=True)
    except Exception:
        logger.warning('Module %s sent a cover image that is not valid base64.', module_catalogue_id)
        raise CoverImageError('The image could not be read. Choose it again.')
    if not raw:
        return ''
    try:
        variants = image_assets.cover_variants(raw)
    except image_assets.ImageRejected as error:
        logger.warning('Module %s sent a cover image that was refused: %s', module_catalogue_id, error)
        raise CoverImageError('Choose a JPG, PNG, GIF, WebP, AVIF or BMP image.')
    try:
        return image_assets.store_cover(raw, variants=variants)
    except Exception:
        logger.exception('Unable to store the cover image for module %s.', module_catalogue_id)
        raise CoverImageError('The image could not be uploaded right now. Try again.')
