"""Whole-file changes: document properties, source employer logos and card text that must fit its box."""

from __future__ import annotations

import math
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Emu, Pt

from progress_reviews_api import slide_cloner as sc
from progress_reviews_api.deck_render.domain.slide_text import _s
from progress_reviews_api.evidence_images import transparent_image


def _set_document_properties(prs, pack) -> None:
    """The file's own title/author metadata, which PDF viewers show as the
    document name. The template still carries its source deck's (another
    learner's file name), so every field is reset for this learner."""
    props = prs.core_properties
    label = pack["review"].get("review_label") or "Progress Review"
    props.title = f"{label} — {_s(pack['learner'].get('full_name'))}"
    props.subject = f"{_s(pack['learner'].get('programme'))} | {label}"
    props.author = "Kent Business College"
    props.last_modified_by = _s(pack["review"].get("generated_by"))
    props.keywords = props.comments = props.category = ""


def _remove_source_employer_logos(prs) -> None:
    """Drop the top-right employer logo (Spinnaker / Exceed Learning
    Partnership) the template inherited from its source decks — it would
    otherwise brand every learner's deck with another employer. The image is
    made transparent rather than the shape deleted, so no shape index moves."""
    width, height = prs.slide_width, prs.slide_height
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.left is None or shape.top is None:
                continue
            if shape.left > width * 0.7 and shape.top < height * 0.1 and shape.width < width * 0.25:
                for picture, _blip in sc._picture_fill_shapes_in([shape]):
                    sc.replace_picture_fill(picture, transparent_image(), slide.part)


def _fit_card_text(shape):
    """Shrink overflowing card text without allowing the box to grow.

    Use a conservative line estimate rather than relying on Office's deferred
    autofit, which can leave text overflowing when a deck is exported to PDF.
    Preserve each run's formatting and the relative size of headings and text.
    """
    frame = shape.text_frame
    width = (shape.width - frame.margin_left - frame.margin_right) / 12700
    height = (shape.height - frame.margin_top - frame.margin_bottom) / 12700
    if width <= 0 or height <= 0:
        return

    def estimated_height(scale):
        total = 0.0
        for paragraph in frame.paragraphs:
            sizes = [run.font.size.pt for run in paragraph.runs if run.font.size]
            size = max(sizes, default=20) * scale
            # Wider characters and wrapping at word boundaries both need more
            # space than a simple character count would suggest.
            chars_per_line = max(1, int(width / (size * 0.62)))
            lines = sum(max(1, math.ceil(len(line) / chars_per_line)) for line in paragraph.text.split('\n'))
            spacing = paragraph.line_spacing
            line_height = max(size * 1.25, (spacing / 12700 * scale) if isinstance(spacing, int) else 0)
            total += lines * line_height
            for gap in (paragraph.space_before, paragraph.space_after):
                if gap is not None:
                    total += gap / 12700 * scale
        return total

    scale = 1.0
    while scale > 0.3 and estimated_height(scale) > height * 0.90:
        scale -= 0.02
    if scale < 1:
        for paragraph in frame.paragraphs:
            for run in paragraph.runs:
                if run.font.size:
                    run.font.size = Pt(run.font.size.pt * scale)
            if isinstance(paragraph.line_spacing, int):
                paragraph.line_spacing = Emu(int(paragraph.line_spacing * scale))
            for attr in ('space_before', 'space_after'):
                value = getattr(paragraph, attr)
                if value is not None:
                    setattr(paragraph, attr, Emu(int(value * scale)))
    frame.auto_size = MSO_AUTO_SIZE.NONE
