"""Writes into the template's shapes by fixed index: text, stat cards, paragraphs, bullets, tables, breadcrumbs and evidence photos."""

from __future__ import annotations

from progress_reviews_api import slide_cloner as sc
from progress_reviews_api import text_fit as fit
from progress_reviews_api.deck_render.domain.slide_text import _breadcrumb
from progress_reviews_api.review_pack import NOT_AVAILABLE


def _shapes(slide):
    return list(slide.shapes)


def _shape_in_group(slide, group_index: int, child_index: int):
    """Reach a shape nested one level inside a top-level group — the template
    puts some full-width banner text (e.g. the Review Snapshot's closing
    "Overall:" judgement bar) inside a group with its background rectangle."""
    shapes = _shapes(slide)
    if group_index >= len(shapes):
        return None
    children = list(shapes[group_index].shapes)
    return children[child_index] if child_index < len(children) else None


def _set(slide, index: int, text: str) -> None:
    shapes = _shapes(slide)
    if index < len(shapes):
        sc.set_all_text(shapes[index], fit.clamp(text, 400))


#: Short form for the deck's big-number "stat card" shapes (see _set_stat).
_STAT_NOT_AVAILABLE = "N/A"


def _set_stat(slide, index: int, text: str) -> None:
    """Like _set(), but for a big-number stat-card shape the template sizes
    for a short value (e.g. "74%", "195h", "Strong"). These shapes autosize
    to fit their text by growing taller rather than shrinking the font, so
    the full review_pack.NOT_AVAILABLE phrase grows the card tall enough to
    overlap the label sitting directly beneath it. Swap in a short marker
    instead -- the card's own label/sub-caption underneath already says what
    is missing."""
    value = _STAT_NOT_AVAILABLE if text == NOT_AVAILABLE else fit.clamp(text, 16)
    _set(slide, index, value)


def _set_in_group(slide, group_index: int, child_index: int, text: str) -> None:
    shape = _shape_in_group(slide, group_index, child_index)
    if shape is not None:
        sc.set_all_text(shape, fit.clamp(text, 400))


def _set_para(slide, index: int, para_index: int, text: str) -> None:
    shapes = _shapes(slide)
    if index < len(shapes):
        sc.set_paragraph_text(shapes[index], para_index, fit.clamp(text, 220))


def _set_bullets(slide, index: int, items: list, *, header_count: int = 1, limit: int = 5, prefix: str = "• ") -> None:
    shapes = _shapes(slide)
    if index >= len(shapes):
        return
    kept, overflow = fit.cap_list(items, limit)
    kept = [f"{prefix}{fit.bullet_line(item)}" for item in kept]
    if overflow:
        kept.append(f"{prefix}+{overflow} more — see the review pack for the rest.")
    sc.set_bullet_paragraphs(shapes[index], kept, header_count=header_count)


def _table(slide, occurrence: int = 0):
    return sc.find_table_shape(slide, occurrence)


def _set_breadcrumb(slide, pack, *, index: int = 3) -> None:
    _set(slide, index, _breadcrumb(pack))


def _photo_shapes(slide):
    """The evidence-photo picture-fill shapes on a slide, excluding the 3
    chrome images (background/logo/banner) and the wide decorative banner
    strip that some slides also carry — identified by aspect ratio, since the
    banner is far wider-than-tall relative to any real evidence photo."""
    pics = sc.picture_fill_shapes(slide)[3:]
    photos = []
    for shape, blip in pics:
        if shape.width and shape.height and (shape.width / shape.height) < 3:
            photos.append((shape, blip))
    return photos
