"""Renders a learner's Progress Review PPTX by CLONING the real KBC template
(templates/kbc_progress_review_template.pptx) and mutating its text, tables
and evidence-photo fills in place — never rebuilding shapes from scratch.

The template is itself a merge of two real, human-produced KBC Progress
Review decks (see progress_reviews_api/README.md for the full provenance and
the extracted design report). Its 19 slides, in order:

  0  Title
  1  Review Snapshot
  2  Progress Review Closure & Next Learning Phase
  3  Attendance & Engagement
  4  Programme Progress, OTJ & LMS
  5  EPA Readiness & Evidence Admin
  6  Assignments Submitted (3 evidence blocks)
  7  Assignment Portfolio Review
  8  Evidence Detail #1
  9  Evidence Detail #2
  10 Evidence Detail #3
  11 Workplace Application & Impact
  12 KSBs Evidenced: Knowledge (table)
  13 KSBs Evidenced: Skills (2 tables)
  14 KSBs Evidenced: Behaviours (table + evidence-row)
  15 Priority KSBs to Strengthen Next
  16 SMART Targets & Action Plan
  17 Professional Responsibilities & EPA Brief
  18 Manager Questions

Every shape index below was read directly off the template (see the
extraction scripts referenced in the README) — this module does no shape
searching by content, since the template's shape order is fixed and stable
for every generation run. A pack value equal to review_pack.NOT_AVAILABLE (or
missing) is written to the slide literally, exactly as the rest of this
feature never hides a gap — it never becomes a blank or a guess.

The code now lives in ``progress_reviews_api/deck_render/{domain,application,infrastructure}/``;
this module re-exports every moved name and stays the import point (``mcm.py`` reads its
helpers as ``gen.<name>``).
"""
from __future__ import annotations

import io  # noqa: F401 - pptx_generator.py stays the patch point
import logging  # noqa: F401 - pptx_generator.py stays the patch point
import math  # noqa: F401 - pptx_generator.py stays the patch point
import os  # noqa: F401 - pptx_generator.py stays the patch point
from pathlib import Path  # noqa: F401 - pptx_generator.py stays the patch point

from pptx import Presentation  # noqa: F401 - pptx_generator.py stays the patch point
from pptx.enum.text import MSO_AUTO_SIZE  # noqa: F401 - pptx_generator.py stays the patch point
from pptx.util import Emu, Pt  # noqa: F401 - pptx_generator.py stays the patch point

from . import slide_cloner as sc  # noqa: F401 - pptx_generator.py stays the patch point
from . import text_fit as fit  # noqa: F401 - pptx_generator.py stays the patch point
from .evidence_images import ImageFetcher, default_image_fetcher, fit_to_frame, placeholder, transparent_image  # noqa: F401 - pptx_generator.py stays the patch point
from .pptx_theme import THEME  # noqa: F401 - pptx_generator.py stays the patch point
from .review_pack import NOT_AVAILABLE, evidence_pool_keys  # noqa: F401 - pptx_generator.py stays the patch point
from progress_reviews_api.deck_render.infrastructure.template_files import (  # noqa: F401 - pptx_generator.py stays the patch point
    DEFAULT_TEMPLATE_PATH,
    DEFAULT_TEMPLATE_VERSION,
    TEMPLATE_DIR,
    TEMPLATE_PATH,
    resolve_template_path,
)
from progress_reviews_api.deck_render.domain.slide_text import (  # noqa: F401 - pptx_generator.py stays the patch point
    MONTH_LABEL,
    _breadcrumb,
    _date_label,
    _hours,
    _month_range_label,
    _pct,
    _rag_label_and_tone,
    _s,
)
from progress_reviews_api.deck_render.infrastructure.shape_writes import (  # noqa: F401 - pptx_generator.py stays the patch point
    _STAT_NOT_AVAILABLE,
    _photo_shapes,
    _set,
    _set_breadcrumb,
    _set_bullets,
    _set_in_group,
    _set_para,
    _set_stat,
    _shape_in_group,
    _shapes,
    _table,
)
from progress_reviews_api.deck_render.application.summary_slides import (  # noqa: F401 - pptx_generator.py stays the patch point
    _populate_attendance,
    _populate_closure,
    _populate_epa,
    _populate_progress_otj_lms,
    _populate_snapshot,
    _populate_title,
)
from progress_reviews_api.deck_render.application.evidence_slides import (  # noqa: F401 - pptx_generator.py stays the patch point
    _EVIDENCE_DETAIL_LAYOUT,
    _evidence_blocks,
    _populate_assignments,
    _populate_evidence_detail,
    _populate_portfolio_review,
    _populate_workplace_impact,
)
from progress_reviews_api.deck_render.application.ksb_slides import (  # noqa: F401 - pptx_generator.py stays the patch point
    _populate_ksb_behaviours_slide,
    _populate_ksb_table_slide,
    _populate_priority_ksbs,
)
from progress_reviews_api.deck_render.application.plan_slides import (  # noqa: F401 - pptx_generator.py stays the patch point
    _populate_manager_questions,
    _populate_professional_responsibilities,
    _populate_smart_targets,
)
from progress_reviews_api.deck_render.infrastructure.deck_file import (  # noqa: F401 - pptx_generator.py stays the patch point
    _fit_card_text,
    _remove_source_employer_logos,
    _set_document_properties,
)
from progress_reviews_api.deck_render.application.deck_builder import (  # noqa: F401 - pptx_generator.py stays the patch point
    generate_progress_review_pptx,
    render_progress_review,
)

logger = logging.getLogger(__name__)


from .deck_render.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("deck_render",))
