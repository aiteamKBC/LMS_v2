"""Module and Free Course artwork is stored as small immutable WebP files.

No database and no storage account: ``upload_storage`` is replaced by an
in-memory stub, and real images are made with Pillow.

What it guards:

* an inline ``data:`` image never reaches the column (it was once 83% of the
  module list response); the column holds a short URL instead;
* every width is written once, as WebP, named by the source bytes, with the
  immutable cache header, and never upscaled;
* SVG and anything Pillow cannot read are refused, so no script-carrying file
  is served from our origin;
* a pasted URL and '' (remove the cover) pass through untouched.

    python -m unittest curriculum_api.catalogue.tests.test_module_cover_storage_no_db
"""
import base64
import io
import os
import unittest
from unittest import mock

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.test import override_settings  # noqa: E402
from PIL import Image  # noqa: E402

from curriculum_api.catalogue.infrastructure import upload_storage  # noqa: E402
from curriculum_api.catalogue.domain.authoring_errors import CoverImageError  # noqa: E402
from curriculum_api.catalogue.infrastructure import image_assets  # noqa: E402
from curriculum_api.catalogue.infrastructure.cover_image_storage import stored_module_cover_image  # noqa: E402


def image_bytes(size=(2000, 1000), fmt='PNG', mode='RGB'):
    buffer = io.BytesIO()
    Image.new(mode, size, (91, 33, 182, 255)[:len(mode)] if mode != 'RGB' else (91, 33, 182)).save(buffer, fmt)
    return buffer.getvalue()


def data_uri(raw, content_type='image/png'):
    return f'data:{content_type};base64,' + base64.b64encode(raw).decode()


class StubStorage:
    def __init__(self, fail=False):
        self.saved = {}
        self.fail = fail

    def store(self, file_obj, relative_path, content_type='', cache_control=''):
        if self.fail:
            raise OSError('bucket unavailable')
        self.saved[relative_path] = (content_type, cache_control, file_obj.read())
        return relative_path

    def exists(self, relative_path):
        return relative_path in self.saved


class CoverStorageTests(unittest.TestCase):
    def setUp(self):
        self.storage = StubStorage()
        no_cdn = override_settings(PUBLIC_MEDIA_BASE_URL='')
        no_cdn.enable()
        self.addCleanup(no_cdn.disable)
        patches = [
            mock.patch.object(upload_storage, 'store', self.storage.store),
            mock.patch.object(upload_storage, 'exists', self.storage.exists),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_an_inline_image_becomes_a_short_url_to_the_800px_webp(self):
        result = stored_module_cover_image('MOD-1', data_uri(image_bytes()))
        self.assertTrue(result.startswith('/curriculum_api/curriculum/uploads/media/images/covers/'), result)
        self.assertTrue(result.endswith('-800.webp'))
        self.assertLess(len(result), 200)
        self.assertTrue(image_assets.is_stored_cover(result))

    def test_every_width_is_stored_once_as_immutable_webp(self):
        stored_module_cover_image('MOD-2', data_uri(image_bytes()))
        self.assertEqual(len(self.storage.saved), len(image_assets.COVER_WIDTHS))
        widths = set()
        for path, (content_type, cache_control, raw) in self.storage.saved.items():
            self.assertEqual(content_type, 'image/webp')
            self.assertEqual(cache_control, 'public, max-age=31536000, immutable')
            with Image.open(io.BytesIO(raw)) as picture:
                self.assertEqual(picture.format, 'WEBP')
                widths.add(picture.width)
        self.assertEqual(widths, set(image_assets.COVER_WIDTHS))

    def test_the_same_picture_twice_is_one_set_of_objects(self):
        raw = image_bytes()
        first = stored_module_cover_image('MOD-3', data_uri(raw))
        second = stored_module_cover_image('FREECOURSE-3', data_uri(raw))
        self.assertEqual(first, second)
        self.assertEqual(len(self.storage.saved), len(image_assets.COVER_WIDTHS))

    def test_a_small_picture_is_never_upscaled(self):
        stored_module_cover_image('MOD-4', data_uri(image_bytes((300, 200), mode='RGBA'), 'image/png'))
        for _type, _cache, raw in self.storage.saved.values():
            with Image.open(io.BytesIO(raw)) as picture:
                self.assertEqual(picture.size, (300, 200))

    def test_svg_and_unreadable_images_are_refused(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        for value in (
            data_uri(svg, 'image/svg+xml'),
            data_uri(b'not an image', 'image/png'),
            'data:image/png;base64,!!!!',
            'data:image/svg+xml;utf8,<svg></svg>',
        ):
            with self.subTest(value=value[:40]), self.assertRaises(CoverImageError):
                stored_module_cover_image('MOD-5', value)
        self.assertEqual(self.storage.saved, {})

    def test_storage_failing_refuses_the_save_instead_of_keeping_base64(self):
        self.storage.fail = True
        with self.assertRaises(CoverImageError):
            stored_module_cover_image('MOD-6', data_uri(image_bytes()))

    def test_a_pasted_url_and_an_empty_value_pass_through(self):
        self.assertEqual(stored_module_cover_image('MOD-7', 'https://example.invalid/a.png'), 'https://example.invalid/a.png')
        self.assertEqual(stored_module_cover_image('MOD-7', ''), '')
        self.assertEqual(stored_module_cover_image('MOD-7', None), '')
        self.assertEqual(self.storage.saved, {})

    def test_a_cdn_origin_is_used_when_configured(self):
        with override_settings(PUBLIC_MEDIA_BASE_URL='https://cdn.example.invalid'):
            result = stored_module_cover_image('MOD-8', data_uri(image_bytes()))
        self.assertTrue(result.startswith('https://cdn.example.invalid/media/images/covers/'), result)


if __name__ == '__main__':
    unittest.main(verbosity=2)
