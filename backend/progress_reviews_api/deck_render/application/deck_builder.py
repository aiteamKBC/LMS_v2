"""Clone the KBC template, populate all 19 slides and return the deck."""

from __future__ import annotations

import io
import logging
from pptx import Presentation

from progress_reviews_api.deck_render.application.evidence_slides import (
    _populate_assignments,
    _populate_evidence_detail,
    _populate_portfolio_review,
    _populate_workplace_impact,
)
from progress_reviews_api.deck_render.application.ksb_slides import (
    _populate_ksb_behaviours_slide,
    _populate_ksb_table_slide,
    _populate_priority_ksbs,
)
from progress_reviews_api.deck_render.application.plan_slides import (
    _populate_manager_questions,
    _populate_professional_responsibilities,
    _populate_smart_targets,
)
from progress_reviews_api.deck_render.application.summary_slides import (
    _populate_attendance,
    _populate_closure,
    _populate_epa,
    _populate_progress_otj_lms,
    _populate_snapshot,
    _populate_title,
)
from progress_reviews_api.deck_render.infrastructure.deck_file import (
    _fit_card_text,
    _remove_source_employer_logos,
    _set_document_properties,
)
from progress_reviews_api.deck_render.infrastructure.shape_writes import (
    _set,
    _set_breadcrumb,
    _table,
)
from progress_reviews_api.deck_render.infrastructure.template_files import resolve_template_path
from progress_reviews_api.evidence_images import ImageFetcher, default_image_fetcher

logger = logging.getLogger('progress_reviews_api.pptx_generator')


def generate_progress_review_pptx(pack: dict, *, fetch_image: ImageFetcher = default_image_fetcher) -> bytes:
    """Clone the KBC template and populate all 19 slides from `pack`."""
    prs = render_progress_review(pack, fetch_image=fetch_image)
    # These cards have fixed backgrounds and neighbouring elements, but the
    # template lets their text boxes grow beyond them. Keep each box within
    # its designed bounds and scale its text before the deck is rendered.
    # Apply this after the shared render so legacy MCM layouts are unaffected.
    for slide_index, shape_indices in ((1, (31, 33)), (6, (10, 16, 22)), (16, (8, 9, 12, 15))):
        for shape_index in shape_indices:
            _fit_card_text(prs.slides[slide_index].shapes[shape_index])
    _remove_source_employer_logos(prs)
    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


def render_progress_review(pack: dict, *, fetch_image: ImageFetcher = default_image_fetcher):
    """The populated Presentation, before source-deck logos are removed —
    callers that address shapes by index (mcm.py) must do so at this stage."""
    prs = Presentation(str(resolve_template_path()))
    _set_document_properties(prs, pack)
    slides = list(prs.slides)
    if len(slides) != 19:
        raise RuntimeError(f"Progress Review template must have 19 slides, found {len(slides)}.")

    _populate_title(slides[0], pack)

    # Slides 2, 16, 17 and 18 carry the breadcrumb at a different shape index
    # than every other content slide (title/subheading/breadcrumb order is not
    # consistent across the template's two source decks) — each populate
    # function below sets its own breadcrumb at the correct index instead.
    for index in range(1, 19):
        if index in (2, 16, 17, 18):
            continue
        _set_breadcrumb(slides[index], pack)

    _populate_snapshot(slides[1], pack)
    _populate_closure(slides[2], pack)
    _populate_attendance(slides[3], pack)
    _populate_progress_otj_lms(slides[4], pack)
    _populate_epa(slides[5], pack)
    _populate_assignments(slides[6], pack)
    _populate_portfolio_review(slides[7], pack)
    used = _populate_evidence_detail(slides[8], pack, 0, 0, fetch_image)
    used += _populate_evidence_detail(slides[9], pack, used, 1, fetch_image)
    _populate_evidence_detail(slides[10], pack, used, 2, fetch_image)
    _populate_workplace_impact(slides[11], pack)

    learner_name = pack["learner"].get("full_name")
    _set(slides[12], 5, f"Full standard wording shown for the Knowledge areas evidenced through {learner_name}'s assignments and workplace activity.")
    _set(slides[13], 5, f"Skill evidence evidenced through {learner_name}'s assignments and workplace activity.")
    _set(slides[14], 5, f"Behavioural evidence shown for {learner_name}'s programme to date.")

    knowledge_overflow = _populate_ksb_table_slide(slides[12], pack["ksbs"].get("knowledge_evidenced", []))
    skills = pack["ksbs"].get("skills_evidenced", [])
    skills_table_1_capacity = len(_table(slides[13], 0).table.rows) - 1 if _table(slides[13], 0) else 0
    _populate_ksb_table_slide(slides[13], skills[:skills_table_1_capacity], occurrence=0)
    _populate_ksb_table_slide(slides[13], skills[skills_table_1_capacity:], occurrence=1)
    _populate_ksb_behaviours_slide(slides[14], pack["ksbs"].get("behaviours_evidenced", []))

    _populate_priority_ksbs(slides[15], pack)
    _populate_smart_targets(slides[16], pack)
    _populate_professional_responsibilities(slides[17], pack)
    _populate_manager_questions(slides[18], pack)

    if knowledge_overflow:
        logger.info("Progress review PPTX: %s Knowledge KSB row(s) did not fit the template table.", knowledge_overflow)

    return prs
