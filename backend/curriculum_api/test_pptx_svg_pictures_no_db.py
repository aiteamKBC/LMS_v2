"""SVG-only slide pictures; uses only temporary files and no database."""

import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI
from pptx.oxml.ns import qn
from pptx.util import Inches

from curriculum_api.pptx_slides import SVG_BLIP, _deck_model

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
SVG_ICON = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32">'
    b'<rect x="4" y="4" width="24" height="24" fill="#aa2b00"/></svg>'
)


def png_bytes():
    buffer = io.BytesIO()
    Image.new('RGB', (8, 8), (0, 128, 255)).save(buffer, format='PNG')
    return buffer.getvalue()


class SvgOnlyPictureTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def render(self, svg_payload=None):
        """A one-slide deck with one picture; with svg_payload, the picture is SVG-only."""
        picture_file = self.root / 'picture.png'
        picture_file.write_bytes(png_bytes())
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        picture = slide.shapes.add_picture(str(picture_file), Inches(1), Inches(1), Inches(1), Inches(1))
        if svg_payload is not None:
            # The shape an add-in such as Slido writes: no PNG in a:blip, only the SVG extension.
            svg_part = Part(PackURI('/ppt/media/image-test.svg'), 'image/svg+xml', slide.part.package, svg_payload)
            rel_id = slide.part.relate_to(svg_part, RT.IMAGE)
            blip = picture._element.find('.//' + qn('a:blip'))
            del blip.attrib[qn('r:embed')]
            ext_list = etree.SubElement(blip, qn('a:extLst'))
            ext = etree.SubElement(ext_list, qn('a:ext'), uri='{96DAC541-7B7A-43D3-8B79-37D633B846F1}')
            etree.SubElement(ext, SVG_BLIP).set(qn('r:embed'), rel_id)
        source = self.root / 'deck.pptx'
        presentation.save(source)
        output = self.root / 'rendered'
        output.mkdir()
        deck = _deck_model(source, output, '/curriculum_api/curriculum/uploads/_slide_renders/test')
        return deck, output

    def images(self, deck):
        return [shape for shape in deck['slides'][0]['shapes'] if shape['kind'] == 'image']

    def test_svg_only_picture_is_rendered_as_png(self):
        deck, output = self.render(SVG_ICON)
        images = self.images(deck)
        self.assertEqual(len(images), 1)
        written = output / images[0]['src'].rsplit('/', 1)[-1]
        self.assertTrue(written.name.endswith('.png'))
        self.assertTrue(written.read_bytes().startswith(PNG_SIGNATURE))
        # The SVG itself is never served from the LMS origin.
        self.assertFalse(list(output.glob('*.svg')))

    def test_unreadable_svg_only_picture_is_skipped_without_failing_the_deck(self):
        deck, output = self.render(b'not an svg at all')
        self.assertEqual(deck['slideCount'], 1)
        self.assertEqual(self.images(deck), [])
        self.assertFalse(list(output.glob('*.svg')))

    def test_ordinary_png_picture_is_unchanged(self):
        deck, output = self.render()
        images = self.images(deck)
        self.assertEqual(len(images), 1)
        written = output / images[0]['src'].rsplit('/', 1)[-1]
        self.assertEqual(written.read_bytes(), png_bytes())


if __name__ == '__main__':
    unittest.main()
