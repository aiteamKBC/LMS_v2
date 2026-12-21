"""Ledger endpoints for the REAL (auditor-copy) workspace.

These power the copy of the Learner Log Pro app (``/workspace/auditor-copy``).
Unlike ``learner_log_views`` — which reads the wide ``Audit.mre`` table — these
views read a single JSON column: ``Audit.learner_match.programme_structure``.

Only the learners on the exact programme ``Level 6 Project Controls Professional``
are served (6 rows at the time of writing). Each of those rows stores a
``programme_structure`` JSON of the shape::

    {
      "programme": "Level 6 Project Controls Professional",
      "months": [
        {
          "month": "October 2024",
          "date": "2024-10-01",
          "hours": {"planned": 24.0, "completed": 51.32},
          "LMS activities": [ {component_id, title, component_kind, material_type,
                               started_at, completed_at, time_spent_seconds,
                               configured_duration_seconds, preview_url, ...}, ... ],
          "attendance": [ {key, date, module, attended, planned_hours, actual_hours}, ... ],
          "assignment": [ {name, status, due_date, completed_date,
                           planned_hours, actual_hours, assignment_id}, ... ]
        }, ...
      ]
    }

The views flatten that per-month shape into the SAME response contract the copy
UI already consumes (see ``learner-log-pro-copy/lib/api.ts``): a learner-summary
list and a paginated activity list. That way the UI components stay unchanged.

Note: ``Audit.learner_match`` lives on the ``enrolment`` Neon database (same as
``learner_api``), so every query here uses ``connections["enrolment"]`` — this
mirrors how ``audit_api/views.py`` reaches the same table.

This module is now a compatibility facade over ``audit_api/match_ledger/``
(domain, infrastructure and api layers). Every moved name is re-exported here so
``urls.py``, tests and ``mock.patch("audit_api.learner_match_ledger_views.X")``
keep working unchanged.
"""

from django.db import connections  # noqa: F401 - tests patch it here

try:
    from azure.storage.blob import BlobSasPermissions, generate_blob_sas  # noqa: F401 - tests patch it here
except ImportError:  # pragma: no cover - exercised only when optional Azure SDK is absent.
    BlobSasPermissions = None
    generate_blob_sas = None

from audit_api.match_ledger.domain.value_parsing import (  # noqa: F401 - views stays the patch point
    _KSB_TYPE_LABELS,
    _clock,
    _completion_records,
    _iso_date,
    _lms_category,
    _normalize_ksbs,
    _period_label,
    _period_of,
    _stamp_parts,
    _time_from_to,
    _to_float,
    _training_plan_from_audit,
)
from audit_api.match_ledger.domain.session_matching import (  # noqa: F401 - views stays the patch point
    _ATT_KEY_RE,
    _TITLE_DATE_RE,
    _TOKEN_STOP,
    _clean_title,
    _norm_group,
    _parse_attendance_key,
    _recording_course,
    _significant_tokens,
    _title_session_date,
)
from audit_api.match_ledger.domain.structure_mapping import (  # noqa: F401 - views stays the patch point
    _activities_for_row,
    _month_hours_for_row,
    _otjh_for_row,
    _reading_quiz_rows,
)
from audit_api.match_ledger.domain.contract_dates import (  # noqa: F401 - views stays the patch point
    _contract_signature_dates_from_text,
    _normalise_contract_date,
)
from audit_api.match_ledger.domain.profile_values import (  # noqa: F401 - views stays the patch point
    _SKILL_RADAR_CATEGORY_RULES,
    _break_evidence_items,
    _cv_employment_terms,
    _cv_optional_text,
    _employer_details_from_contract_profile,
    _last_learning_evidence_items,
    _merge_matching_cv_employment_terms,
    _normalise_employer_name,
    _normalise_levy_status,
    _partition_evidence_items,
    _skill_radar_characteristic,
    _skill_radar_codes,
    _skill_radar_entry_sort_key,
    _skill_radar_level_score,
    _skill_radar_score_values,
    _skill_radar_snapshot_entries,
    _skill_radar_sort_key,
    _skill_radar_text_category,
)
from audit_api.match_ledger.domain.overlay_values import (  # noqa: F401 - views stays the patch point
    _OVERLAY_CATEGORIES,
    _overlay_number,
    _overlay_timestamp,
    _validate_overlay_activity,
)
from audit_api.match_ledger.infrastructure.ledger_source import (  # noqa: F401 - views stays the patch point
    CONN,
    PROGRAMME_NAME,
    _CACHE_TTL_SECONDS,
    _cache,
    _fetch_profile_row,
    _fetch_profile_source_row,
    _fetch_rows,
    _learner_id,
    _load_rows,
)
from audit_api.match_ledger.infrastructure.contract_files import (  # noqa: F401 - views stays the patch point
    _CONTRACT_SIGNATURE_CACHE_TTL_SECONDS,
    _contract_blob_from_azure_path,
    _contract_preview_url,
    _contract_signature_cache,
    _contract_signature_dates,
    _extract_contract_text,
    _safe_contract_filename,
)
from audit_api.match_ledger.infrastructure.profile_sources import (  # noqa: F401 - views stays the patch point
    _load_profile_learner,
    _load_profile_sources,
)
from audit_api.match_ledger.infrastructure.annotation_store import (  # noqa: F401 - views stays the patch point
    _annotation_payload,
    _ensure_annotation_table,
)
from audit_api.match_ledger.infrastructure.overlay_store import (  # noqa: F401 - views stays the patch point
    _ensure_activity_overlay_table,
    _overlay_learner,
)
from audit_api.match_ledger.api.ledger_views import (  # noqa: F401 - views stays the patch point
    _integer_param,
    activity_learners,
    attendance_session,
    health,
    learner_activities,
    learner_profile,
    learner_summaries,
    quiz_attempt,
)
from audit_api.match_ledger.api.annotation_views import (  # noqa: F401 - views stays the patch point
    activity_annotation,
    save_activity_annotation,
)
from audit_api.match_ledger.api.overlay_views import (  # noqa: F401 - views stays the patch point
    activity_overrides,
)

from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("match_ledger",))
