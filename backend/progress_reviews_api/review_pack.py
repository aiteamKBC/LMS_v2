"""Builds the JSON "progress review pack" for one learner and one 12-week
review period — the intermediate document every Progress Review PPTX is
rendered from (pptx_generator.py consumes exactly this shape, nothing else).

Composes EXISTING learner_api functions rather than re-deriving learner data:
  learner_api.learner_detail.build_learner_detail   profile/programme/KSBs/components
  progress_reviews_api.identity                     validated canonical learner identity
  learner_api.attendance.fetch_kbc_attendance_rows  live KBC attendance register
  learner_api.evidence                              "Learner"."evidence_files" + marking status

Nothing here raises on missing data. Every subsystem call that can fail (a live
DB unreachable, a field simply absent from the schema) appends one line to
`source_warnings` and the affected value becomes NOT_AVAILABLE — never a guess.
Every number that *is* present is a real aggregate of real rows; see each
`_build_*` function's docstring for exactly which rows and columns it reads.

The code now lives in ``progress_reviews_api/pack_assembly/{domain,application,infrastructure}/``;
this module re-exports every moved name and stays the import and patch point.
"""
from __future__ import annotations

import json  # noqa: F401 - review_pack.py stays the patch point
import logging  # noqa: F401 - review_pack.py stays the patch point
from datetime import date, datetime  # noqa: F401 - review_pack.py stays the patch point
from decimal import Decimal, InvalidOperation  # noqa: F401 - review_pack.py stays the patch point

from django.conf import settings  # noqa: F401 - review_pack.py stays the patch point
from django.db import DatabaseError  # noqa: F401 - review_pack.py stays the patch point
from learner_api.progress_rules import progress_record_counts_as_completed  # noqa: F401 - review_pack.py stays the patch point

from .evidence_images import blob_image_ref  # noqa: F401 - review_pack.py stays the patch point
from .identity import LearnerIdentityError  # noqa: F401 - review_pack.py stays the patch point
from .period import ReviewPeriod  # noqa: F401 - review_pack.py stays the patch point
from progress_reviews_api.pack_assembly.domain.pack_values import (  # noqa: F401 - review_pack.py stays the patch point
    NOT_AVAILABLE,
    _clean,
    _iso,
    _num,
    _parse_date,
    _within,
    evidence_pool_keys,
)
from progress_reviews_api.pack_assembly.domain.ksb_progress import (  # noqa: F401 - review_pack.py stays the patch point
    build_ksb_progress,
    completed_component_ids,
    ksb_parent_code,
    ksb_type_code,
    progress_counts_as_achieved,
    recorded_ksb_evidence_codes,
)
from progress_reviews_api.pack_assembly.domain.learner_sections import (  # noqa: F401 - review_pack.py stays the patch point
    _build_learner_section,
    _build_otj_section,
    _build_progress_section,
    _build_review_section,
    _programme_elapsed_fraction,
)
from progress_reviews_api.pack_assembly.domain.evidence_classes import (  # noqa: F401 - review_pack.py stays the patch point
    _classify_evidence,
    _normalize_training_plan_details,
)
from progress_reviews_api.pack_assembly.domain.ksb_sections import (  # noqa: F401 - review_pack.py stays the patch point
    _build_epa_section,
    _build_ksb_sections,
    _recommend_evidence,
)
from progress_reviews_api.pack_assembly.domain.next_steps import (  # noqa: F401 - review_pack.py stays the patch point
    _build_actions,
    _build_manager_questions,
)
from progress_reviews_api.pack_assembly.infrastructure.attendance_source import (  # noqa: F401 - review_pack.py stays the patch point
    _build_attendance_section,
)
from progress_reviews_api.pack_assembly.infrastructure.evidence_source import (  # noqa: F401 - review_pack.py stays the patch point
    _build_evidence_sections,
)
from progress_reviews_api.pack_assembly.application.pack_builder import (  # noqa: F401 - review_pack.py stays the patch point
    build_review_pack,
)

logger = logging.getLogger(__name__)


from .pack_assembly.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("pack_assembly",))
