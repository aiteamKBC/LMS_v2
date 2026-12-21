"""Auditor-input endpoints for the MANUAL audit workspace.

These power the Manual copy of the Learner Log Pro app
(``/workspace/auditor-manual``). The activity feed itself is served by
``ledger_views`` from the ``Manual_audit`` schema; this module owns the
auditor-entered data:

* per-activity annotations (planned-hours override + KSB notes)
  -> ``"Manual_audit".activity_annotations``
* the create/replace/delete activity overlay
  -> ``"Manual_audit".activity_overrides``
* the rich learner profile (contracts, evidence, ILR, skills radar, ...)
  reading the shared reference sources (``fetching_evidence``,
  ``Audit.learner_match.aptem_training_plan``, ``Audit.ilr_learning_deliveries``)
  but resolving learners from ``"Manual_audit".learners`` and storing every
  write in ``Manual_audit`` tables.

The module intentionally does not import from ``audit_api`` so the automatic
and manual audit systems stay independent.

This module is now a compatibility facade over ``manual_audit_api/match_ledger/``
(domain, infrastructure and api layers). Every moved name is re-exported here so
``urls.py``, ``plan_pickers`` and the tests keep working unchanged.
"""

from manual_audit_api.match_ledger.domain.value_parsing import (  # noqa: F401 - views stays the patch point
    _iso_date,
    _learner_id,
    _training_plan_from_audit,
)
from manual_audit_api.match_ledger.domain.contract_dates import (  # noqa: F401 - views stays the patch point
    _NO_SIGNATURE_DATES,
    _contract_signature_dates_from_text,
    _normalise_contract_date,
)
from manual_audit_api.match_ledger.domain.profile_values import (  # noqa: F401 - views stays the patch point
    _SKILL_RADAR_CATEGORY_RULES,
    _contract_sort_key,
    _first_employment_details,
    _normalise_levy_status,
    _partition_evidence_items,
    _skill_radar_codes,
    _skill_radar_entry_sort_key,
    _skill_radar_level_score,
    _skill_radar_score_values,
    _skill_radar_snapshot_entries,
    _skill_radar_text_category,
)
from manual_audit_api.match_ledger.domain.hours_overrides import (  # noqa: F401 - views stays the patch point
    _HOURS_PERIOD_RE,
    _hours_override_period,
    _hours_override_value,
    _learner_hours_payload,
)
from manual_audit_api.match_ledger.domain.profile_dates import (  # noqa: F401 - views stays the patch point
    _PROFILE_DATE_FIELDS,
    _profile_date_value,
    _profile_dates_payload,
)
from manual_audit_api.match_ledger.domain.overlay_values import (  # noqa: F401 - views stays the patch point
    _OVERLAY_CATEGORIES,
    _overlay_number,
    _overlay_timestamp,
    _validate_overlay_activity,
)
from manual_audit_api.match_ledger.infrastructure.contract_signatures import (  # noqa: F401 - views stays the patch point
    _CONTRACT_SIGNATURE_CACHE_TTL_SECONDS,
    _contract_blob_from_azure_path,
    _contract_signature_cache,
    _contract_signature_dates_many,
    _download_signature_dates,
    _ensure_signature_cache_table,
    _extract_contract_text,
    _safe_contract_filename,
)
from manual_audit_api.match_ledger.infrastructure.profile_sources import (  # noqa: F401 - views stays the patch point
    _load_profile_learner,
    _load_profile_sources,
)
from manual_audit_api.match_ledger.infrastructure.annotation_store import (  # noqa: F401 - views stays the patch point
    _annotation_payload,
    _ensure_annotation_table,
)
from manual_audit_api.match_ledger.infrastructure.hours_store import (  # noqa: F401 - views stays the patch point
    _ensure_learner_hours_table,
)
from manual_audit_api.match_ledger.infrastructure.profile_dates_store import (  # noqa: F401 - views stays the patch point
    _apply_profile_date_overrides,
    _ensure_profile_dates_table,
)
from manual_audit_api.match_ledger.infrastructure.overlay_store import (  # noqa: F401 - views stays the patch point
    _ensure_activity_overlay_table,
    _overlay_learner,
)
from manual_audit_api.match_ledger.api.profile_views import (  # noqa: F401 - views stays the patch point
    health,
    learner_profile,
)
from manual_audit_api.match_ledger.api.annotation_views import (  # noqa: F401 - views stays the patch point
    activity_annotation,
    save_activity_annotation,
)
from manual_audit_api.match_ledger.api.override_views import (  # noqa: F401 - views stays the patch point
    learner_hours,
    learner_profile_dates,
)
from manual_audit_api.match_ledger.api.overlay_views import (  # noqa: F401 - views stays the patch point
    activity_overrides,
)

from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("match_ledger",))
