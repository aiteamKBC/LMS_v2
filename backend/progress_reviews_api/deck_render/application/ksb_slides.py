"""KSB tables, behaviours and priority KSB slides."""

from __future__ import annotations

from progress_reviews_api import slide_cloner as sc
from progress_reviews_api import text_fit as fit
from progress_reviews_api.deck_render.infrastructure.shape_writes import (
    _set,
    _set_in_group,
    _shape_in_group,
    _table,
)
from progress_reviews_api.review_pack import NOT_AVAILABLE


def _populate_ksb_table_slide(slide, rows: list, *, occurrence: int = 0):
    table_shape = _table(slide, occurrence)
    if not table_shape:
        return 0
    max_rows = len(table_shape.table.rows) - 1  # minus header
    for i in range(max_rows):
        if i < len(rows):
            sc.set_table_cell(table_shape, i + 1, 0, rows[i]["code"])
            sc.set_table_cell(table_shape, i + 1, 1, fit.clamp(rows[i]["description"], 300))
        else:
            sc.set_table_cell(table_shape, i + 1, 0, "")
            sc.set_table_cell(table_shape, i + 1, 1, "")
    return max(0, len(rows) - max_rows)


def _populate_ksb_behaviours_slide(slide, rows: list):
    overflow = _populate_ksb_table_slide(slide, rows)
    _set(slide, 9, ", ".join(item["code"] for item in rows) or NOT_AVAILABLE)
    return overflow


def _populate_priority_ksbs(slide, pack):
    priority = pack["ksbs"].get("priority_next", [])
    _set(slide, 5, (
        f"These are not concerns; they are the next evidence-building opportunities "
        f"to make {pack['learner'].get('full_name')}'s portfolio more rounded."
    ))
    slots = [(8, 9, 10), (13, 14, 15), (18, 19, 20), (23, 24, 25)]
    for i, (code_group_idx, title_idx, idea_idx) in enumerate(slots):
        if i < len(priority):
            item = priority[i]
            _set_in_group(slide, code_group_idx, 1, item["code"])
            _set(slide, title_idx, fit.clamp(item["description"], 70))
            _set(slide, idea_idx, f"Evidence idea: {fit.bullet_line(item['how_to_evidence'], 180)}")
        else:
            _set_in_group(slide, code_group_idx, 1, NOT_AVAILABLE)
            _set(slide, title_idx, NOT_AVAILABLE)
            _set(slide, idea_idx, NOT_AVAILABLE)

    decision_bar = _shape_in_group(slide, 27, 1)
    if decision_bar is not None:
        codes = ", ".join(item["code"] for item in priority[:2]) or NOT_AVAILABLE
        sc.set_all_text(decision_bar, fit.clamp(
            f"Suggested manager decision: agree one live project where {pack['learner'].get('full_name')} can evidence {codes}.", 200,
        ))
