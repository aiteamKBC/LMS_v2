"""Assignment, portfolio, evidence detail and workplace impact slides."""

from __future__ import annotations

import logging

from progress_reviews_api import slide_cloner as sc
from progress_reviews_api import text_fit as fit
from progress_reviews_api.deck_render.domain.slide_text import _date_label, _month_range_label, _s
from progress_reviews_api.deck_render.infrastructure.shape_writes import (
    _photo_shapes,
    _set,
    _set_bullets,
    _set_in_group,
    _set_para,
    _set_stat,
    _shape_in_group,
)
from progress_reviews_api.evidence_images import ImageFetcher, fit_to_frame, placeholder
from progress_reviews_api.review_pack import NOT_AVAILABLE, evidence_pool_keys

logger = logging.getLogger('progress_reviews_api.pptx_generator')


def _evidence_blocks(pack, limit=3):
    pool = [item for key in evidence_pool_keys(pack) for item in pack.get(key) or []]
    kept, _overflow = fit.cap_list(pool, limit)
    return kept


def _populate_assignments(slide, pack):
    review = pack["review"]
    month_label = _month_range_label(review["review_period_start"], review["review_period_end"])
    _set(slide, 4, f"Assignments Submitted: {month_label}")
    _set(slide, 5, f"The top evidence submitted in the review window, grouped into logical blocks with its workplace and KSB value.")

    blocks = _evidence_blocks(pack, 3)
    slots = [(8, 9, 10, 11), (14, 15, 16, 17), (20, 21, 22, 23)]
    for i, (label_group_idx, title_idx, detail_idx, value_idx) in enumerate(slots):
        if i < len(blocks):
            item = blocks[i]
            label = _date_label(item.get("evidence_date")) if item.get("evidence_date") != NOT_AVAILABLE else f"Item {i + 1}"
            _set_in_group(slide, label_group_idx, 1, label)
            _set(slide, title_idx, fit.clamp(item.get("evidence_title"), 60))
            _set(slide, detail_idx, f"• {fit.bullet_line(item.get('evidence_summary'), 160)}")
            ksb = ", ".join(item.get("ksb_mappings") or []) or "workplace application"
            _set(slide, value_idx, f"Evidence value: {item.get('evidence_strength')}, evidences {ksb}")
        else:
            _set_in_group(slide, label_group_idx, 1, NOT_AVAILABLE)
            _set(slide, title_idx, NOT_AVAILABLE)
            _set(slide, detail_idx, NOT_AVAILABLE)
            _set(slide, value_idx, NOT_AVAILABLE)

    next_step = _shape_in_group(slide, 25, 1)
    if next_step is not None:
        sc.set_all_text(next_step, "Next step: ensure every assignment is linked to one or more artefacts and a short reflection.")


def _populate_portfolio_review(slide, pack):
    evidence, ksbs = pack["evidence"], pack["ksbs"]
    _set(slide, 5, "An honest read on evidence quality, and what it will take to make the portfolio EPA-ready.")
    blocks = _evidence_blocks(pack, 3)
    slots = [(8, 9, 10), (13, 14, 15), (18, 19, 20)]
    for i, (strength_idx, title_idx, note_idx) in enumerate(slots):
        if i < len(blocks):
            item = blocks[i]
            _set_stat(slide, strength_idx, item.get("evidence_strength", NOT_AVAILABLE).title())
            _set(slide, title_idx, fit.clamp(item.get("evidence_title"), 40))
            _set(slide, note_idx, "Good for " + ", ".join(item.get("ksb_mappings") or []) if item.get("ksb_mappings") else NOT_AVAILABLE)
        else:
            _set_stat(slide, strength_idx, NOT_AVAILABLE)
            _set(slide, title_idx, NOT_AVAILABLE)
            _set(slide, note_idx, NOT_AVAILABLE)

    _set_stat(slide, 23, _s(pack["epa"].get("current_readiness")))
    _set(slide, 25, "Upload & map evidence")

    accepted = sum(1 for e in evidence if e.get("manager_verification_status") == "accepted")
    already_strong = [f"{accepted} evidence item(s) already manager-verified." if accepted else "No manager-verified evidence yet this period."]
    _set_bullets(slide, 27, already_strong, header_count=1)
    epa_ready = ["Add a one-page evidence cover sheet mapping each item to its KSBs and outcome."]
    _set_bullets(slide, 29, epa_ready, header_count=1)

    best_practice = _shape_in_group(slide, 31, 1)
    if best_practice is not None:
        sc.set_all_text(best_practice, fit.clamp(
            f"Best practice: show the assessor what changed because {pack['learner'].get('full_name')} did the work.", 160,
        ))


# Evidence detail slides do not have uniform capacity — slide 8 (the first)
# has 4 photo/caption slots, slides 9 and 10 have 3 each (10 total across the
# three slides). The closing OTJ/value bar's group index shifts accordingly.
_EVIDENCE_DETAIL_LAYOUT = {
    0: {"caption_indices": [10, 13, 16, 19], "bar_group": 21},
    1: {"caption_indices": [10, 13, 16], "bar_group": 18},
    2: {"caption_indices": [10, 13, 16], "bar_group": 18},
}


def _populate_evidence_detail(slide, pack, slot_offset: int, month_index: int, fetch_image: ImageFetcher):
    layout = _EVIDENCE_DETAIL_LAYOUT[month_index]
    caption_indices = layout["caption_indices"]
    blocks = _evidence_blocks(pack, 999)
    items = blocks[slot_offset : slot_offset + len(caption_indices)]

    review = pack["review"]
    label = _month_range_label(review["review_period_start"], review["review_period_end"])
    _set(slide, 4, f"Additional Job Activities: {label}" if month_index == 0 else f"Additional Evidence {month_index + 1}: {label}")
    _set(slide, 5, "Strongest evidence found for this review period, with the OTJ time it represents.")

    bullets = [fit.bullet_line(item.get("evidence_summary")) for item in items] or [NOT_AVAILABLE]
    _set_bullets(slide, 7, bullets, header_count=1, limit=5)
    _set_para(slide, 7, 0, f"Strongest evidence: {label}")

    photos = _photo_shapes(slide)
    for i, caption_idx in enumerate(caption_indices):
        item = items[i] if i < len(items) else None
        _set(slide, caption_idx, fit.clamp(item.get("evidence_title"), 45) if item else NOT_AVAILABLE)
        if i >= len(photos):
            continue
        shape, _blip = photos[i]
        data = None
        if item:
            url = item.get("image_or_screenshot_link")
            raw = fetch_image(url) if url and url != NOT_AVAILABLE else None
            data = fit_to_frame(raw, shape.width, shape.height) if raw else None
        if data is None:
            data = placeholder(shape.width, shape.height, "No image uploaded" if item else "No evidence")
        try:
            sc.replace_picture_fill(shape, data, slide.part)
        except Exception as exc:
            logger.warning("Progress review PPTX: could not embed evidence image: %s", exc)

    bar = _shape_in_group(slide, layout["bar_group"], 1)
    if bar is not None:
        codes = sorted({code for item in items for code in (item.get("ksb_mappings") or [])})
        text = (
            f"Evidence value: strong evidence for {', '.join(codes)}." if codes
            else f"{len(items)} evidence item(s) found for this period." if items
            else "No qualifying evidence was found for this slot."
        )
        sc.set_all_text(bar, fit.clamp(text, 160))

    return len(items)


def _populate_workplace_impact(slide, pack):
    learner, evidence = pack["learner"], pack["evidence"]
    _set(slide, 4, f"Workplace Application & Impact at {_s(learner.get('employer'))}")
    _set(slide, 5, f"Where the programme has translated into real workplace value at {_s(learner.get('employer'))} this period.")
    accepted = [e for e in evidence if e.get("manager_verification_status") == "accepted"]
    lines = [
        f"{len(accepted)} manager-verified evidence item(s) this period show applied contribution." if accepted else NOT_AVAILABLE,
        NOT_AVAILABLE,
        NOT_AVAILABLE,
        f"Evidence spans {', '.join(sorted({e.get('evidence_type') for e in evidence}))[:120]}." if evidence else NOT_AVAILABLE,
    ]
    for idx, text in zip((9, 13, 17, 21), lines):
        _set(slide, idx, text)
