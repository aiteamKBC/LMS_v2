"""Embedded slide video rendering; uses only temporary files and no database."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pptx import Presentation
from pptx.util import Inches

from curriculum_api.pptx_slides import _deck_model


class EmbeddedSlideVideoTests(unittest.TestCase):
    def render_movie(self, extension, mime_type):
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        video = root / ('lecture' + extension)
        payload = b'\x00\x00\x00\x18ftypmp42synthetic-video'
        video.write_bytes(payload)
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        slide.shapes.add_movie(str(video), Inches(1), Inches(1), Inches(3), Inches(2), mime_type=mime_type)
        source = root / 'lecture.pptx'
        presentation.save(source)
        output = root / 'rendered'
        output.mkdir()
        return _deck_model(source, output, '/curriculum_api/curriculum/uploads/_slide_renders/test'), output, payload

    def test_embedded_mp4_keeps_playable_bytes_and_poster(self):
        self.folder = TemporaryDirectory()
        deck, output, payload = self.render_movie('.mp4', 'video/mp4')
        shapes = deck['slides'][0]['shapes']
        movie = next(shape for shape in shapes if shape['kind'] == 'video')
        self.assertEqual((output / movie['src'].rsplit('/', 1)[-1]).read_bytes(), payload)
        self.assertTrue((output / movie['poster'].rsplit('/', 1)[-1]).is_file())
        self.assertNotIn('note', [shape['kind'] for shape in shapes])

    def test_unsupported_movie_stays_a_label_without_extracted_media(self):
        self.folder = TemporaryDirectory()
        deck, output, _ = self.render_movie('.wmv', 'video/x-ms-wmv')
        self.assertEqual([(shape['kind'], shape.get('label')) for shape in deck['slides'][0]['shapes']],
                         [('note', 'Media clip')])
        self.assertFalse(list(output.glob('video-*')))


if __name__ == '__main__':
    unittest.main()
