"""Assignment-classification API for the Super Admin Evidence page.

The classification pipeline is owned by the fetching service.  This module
reads its output and stores admin decisions in evaluations.manual_selected. It takes the roster from Aptem,
not from the result table, so an active learner with no eligible assignment is
still visible.  Blob names never leave this module: document endpoints resolve
them from the authoritative evidence row only after the learner/run/evidence
relationship has been proved.

This module is now a compatibility facade. The endpoints and their helpers live
in ``login/evidence_classification/{domain,infrastructure,api}/`` and are
re-exported here, so ``login/urls.py`` and the tests keep using
``login.admin_evidence``; blob names still never leave that package.
``forward_attribute_writes`` passes a patch on this module (``_rows``,
``_learner_and_run``, ``_exclusion_source``, ``transaction``...) on to the moved
code. Every ``require_role`` and CSRF gate moved unchanged.
"""
from __future__ import annotations

import ast  # noqa: F401 - admin_evidence stays the patch point
import datetime  # noqa: F401 - admin_evidence stays the patch point
import io  # noqa: F401 - admin_evidence stays the patch point
import json  # noqa: F401 - admin_evidence stays the patch point
import mimetypes  # noqa: F401 - admin_evidence stays the patch point
import re  # noqa: F401 - admin_evidence stays the patch point
import httpx  # noqa: F401 - admin_evidence stays the patch point
from datetime import timedelta  # noqa: F401 - admin_evidence stays the patch point
from pathlib import PurePosixPath  # noqa: F401 - admin_evidence stays the patch point

from django.conf import settings  # noqa: F401 - admin_evidence stays the patch point
from django.db import DatabaseError, connections, transaction  # noqa: F401 - admin_evidence stays the patch point
from django.http import JsonResponse  # noqa: F401 - admin_evidence stays the patch point
from django.utils import timezone  # noqa: F401 - admin_evidence stays the patch point
from django.views.decorators.http import require_GET, require_POST  # noqa: F401 - admin_evidence stays the patch point
from django.views.decorators.csrf import csrf_exempt  # noqa: F401 - admin_evidence stays the patch point

from learner_api import evidence_storage  # noqa: F401 - admin_evidence stays the patch point
from learner_api.aptem_identity import (  # noqa: F401 - admin_evidence stays the patch point
    ADMIN_EVIDENCE_IDENTITY_CTES,
    CURRENT_APTEM_IDENTITY_CTE,
)

from .models import ROLE_ADMIN  # noqa: F401 - admin_evidence stays the patch point
from .permissions import require_role  # noqa: F401 - admin_evidence stays the patch point
from login.evidence_classification.domain.classification_rules import (  # noqa: F401 - admin_evidence stays the patch point
    DEFAULT_PAGE_SIZE,
    EVALUATIONS,
    EVIDENCE_CONTAINER,
    EVIDENCE_ITEMS,
    LEARNER_EVIDENCE,
    MAX_PAGE_SIZE,
    MAX_TEXT_PREVIEW_BYTES,
    RESULT_OPTIONS,
    SORTS,
    TEST_LEARNER_ID,
    _assignment_payload,
    _document_name,
    _iso,
    _json_list,
    _report_text,
    _safe_blob_segment,
    _unclassified_summary,
    _updated_manifest,
)
from login.evidence_classification.infrastructure.evidence_reads import (  # noqa: F401 - admin_evidence stays the patch point
    LATEST_COMPLETED_RUN,
    _audit_alias,
    _authorised_document,
    _exclusion_source,
    _exclusions_available,
    _learner_and_run,
    _manual_available,
    _manual_source,
    _programme_options,
    _report_form_row,
    _rows,
)
from login.evidence_classification.infrastructure.report_sources import (  # noqa: F401 - admin_evidence stays the patch point
    _persist_report_source,
    _start_evidence_reanalysis,
)
from login.evidence_classification.api.responses import (  # noqa: F401 - admin_evidence stays the patch point
    _error,
    _paging,
)
from login.evidence_classification.api.learner_views import (  # noqa: F401 - admin_evidence stays the patch point
    classified_learners,
    learner_assignments,
)
from login.evidence_classification.api.assignment_views import (  # noqa: F401 - admin_evidence stays the patch point
    select_assignment,
    update_ksb_codes,
)
from login.evidence_classification.api.report_views import (  # noqa: F401 - admin_evidence stays the patch point
    report_form,
    save_report_form,
)
from login.evidence_classification.api.document_views import (  # noqa: F401 - admin_evidence stays the patch point
    _document_details,
    evidence_text_preview,
    open_evidence_document,
)


from .evidence_classification.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("evidence_classification",))
