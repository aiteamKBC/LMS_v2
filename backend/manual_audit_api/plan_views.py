"""Plan-builder CRUD endpoints (groups, months, members, activities, progress).

Conventions match the rest of ``manual_audit_api``: plain function views, raw
SQL on ``connections[CONN]``, ``@csrf_exempt`` + manual method checks for
writes, JSON errors, upserts with ensure-table helpers (no migrations).

Editing rules from the design review:
* structural edits write plan tables and are logged to ``plan_events`` —
  plan rows NEVER go through the activity-overrides overlay;
* deletes are soft (``included=false``) so confirmed progress is preserved;
* writes that touch a month a learner has already signed off return
  ``signed_warnings`` so the UI can surface them (the sign-off gate in the UI
  is the only hard block).

This module is now a compatibility facade over ``manual_audit_api/plan/``
(domain, infrastructure and api layers). Every moved name is re-exported here so
``urls.py`` and the tests keep working unchanged.
"""

from manual_audit_api.plan.domain.plan_inputs import (  # noqa: F401 - views stays the patch point
    _MONTH_RE,
    _PROGRESS_STATUSES,
    _add_months,
    _date_or_none,
    _hours,
    _int_or_none,
    _json_or_none,
    _ksbs_or_none,
    _month_label,
    _month_or_none,
    _tp_status_bucket,
    _validate_activity_input,
    _validate_progress_patch,
)
from manual_audit_api.plan.domain.plan_payloads import (  # noqa: F401 - views stays the patch point
    _group_payload,
    _learner_plan_payload,
)
from manual_audit_api.plan.infrastructure.plan_reads import (  # noqa: F401 - views stays the patch point
    _SLUG_SQL,
    _active_member_ids,
    _active_membership_set,
    _activities_payload,
    _activity_group_and_month,
    _aptem_group_learners,
    _group_calendar_months,
    _group_row,
    _learner_rows,
    _lms_group_learners,
    _members_payload,
    _months_payload,
    _signed_warnings,
)
from manual_audit_api.plan.infrastructure.month_sync import (  # noqa: F401 - views stays the patch point
    _seed_group_months_from_plans,
    _seed_months_from_learner_plan,
    _sync_member_months,
    _training_plan_months,
)
from manual_audit_api.plan.infrastructure.progress_store import (  # noqa: F401 - views stays the patch point
    _upsert_progress,
)
from manual_audit_api.plan.api.request_body import (  # noqa: F401 - views stays the patch point
    _actor,
    _body,
)
from manual_audit_api.plan.api.group_views import (  # noqa: F401 - views stays the patch point
    plan_group_detail,
    plan_group_members,
    plan_group_months,
    plan_groups,
    plan_suggest_members,
)
from manual_audit_api.plan.api.learner_views import (  # noqa: F401 - views stays the patch point
    plan_learners,
)
from manual_audit_api.plan.api.activity_views import (  # noqa: F401 - views stays the patch point
    plan_activities,
)
from manual_audit_api.plan.api.progress_views import (  # noqa: F401 - views stays the patch point
    plan_matrix,
    plan_progress,
    plan_progress_bulk,
)
from manual_audit_api.plan.api.training_plan_views import (  # noqa: F401 - views stays the patch point
    plan_group_training_plan,
)

from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("plan",))
