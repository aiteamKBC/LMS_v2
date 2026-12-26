"""Plan-builder picker endpoints — the "select from your group's data" sources.

Every picker scopes to the group's own members first (the design rule: suggest
from the group's data, or build by hand):

* attendance sessions  -> "Manual_audit".learner_attendance grouped by
  (date, module) — sessions at least one member attended;
* materials            -> "Manual_audit".activities, default-scoped to what the
  members actually touched (activity_results), full catalogue as fallback;
* assignments          -> "Last_audit".learner_assignments aggregated by the
  normalised component NAME (component ids are unique per learner);
* KSBs                 -> curriculum.ksb_standard_definitions (the IfATE standard list);
* LMS groups           -> mirror groups/group_learners as membership seeds;
* attendance modules   -> "Last_audit".learner_attendance module -> lecture
  pairs, cohort-wide (the inline activity-row name picker);
* group activities     -> "Last_audit".group_activities x activities with
  per-group title overrides (the same picker's media categories).

The code lives in ``manual_audit_api/picker_sources/{domain,infrastructure,api}/``;
this module is the compatibility facade that ``urls.py`` and tests import and
``mock.patch`` (writes are forwarded through ``views_compat``).
"""

import os  # noqa: F401 - plan_pickers stays the patch point

import psycopg  # noqa: F401 - plan_pickers stays the patch point
from psycopg.conninfo import conninfo_to_dict, make_conninfo  # noqa: F401 - plan_pickers stays the patch point

from django.db import DatabaseError, connections  # noqa: F401 - plan_pickers stays the patch point
from django.http import HttpRequest, JsonResponse  # noqa: F401 - plan_pickers stays the patch point
from django.views.decorators.http import require_GET  # noqa: F401 - plan_pickers stays the patch point

from learner_api.aptem_identity import CURRENT_APTEM_IDENTITY_CTE  # noqa: F401 - plan_pickers stays the patch point
from .common import CONN, duration_min_sql, normalize_lms_category  # noqa: F401 - plan_pickers stays the patch point
from .plan_tables import assignment_name_key, ensure_plan_tables  # noqa: F401 - plan_pickers stays the patch point
from manual_audit_api.picker_sources.domain.picker_values import (  # noqa: F401 - plan_pickers stays the patch point
    _CATALOG_TYPES,
    _date_label,
)
from manual_audit_api.picker_sources.infrastructure.attendance_source import (  # noqa: F401 - plan_pickers stays the patch point
    ATTENDANCE_CONN,
    _KBC_ATTENDANCE_DATABASE,
    _attendance_cursor,
    _kbc_attendance_dsn,
)
from manual_audit_api.picker_sources.infrastructure.plan_members import (  # noqa: F401 - plan_pickers stays the patch point
    _member_ids,
    _plan_learner,
    _programme_variant_rows,
)
from manual_audit_api.picker_sources.api.attendance_views import (  # noqa: F401 - plan_pickers stays the patch point
    picker_attendance_grid,
    picker_attendance_modules,
    picker_attendance_sessions,
)
from manual_audit_api.picker_sources.api.material_views import (  # noqa: F401 - plan_pickers stays the patch point
    picker_group_activities,
    picker_lms_course_materials,
    picker_lms_courses,
    picker_material_content,
    picker_materials,
)
from manual_audit_api.picker_sources.api.assignment_views import (  # noqa: F401 - plan_pickers stays the patch point
    picker_assignment_evidence,
    picker_assignments,
    picker_ksbs,
)
from manual_audit_api.picker_sources.api.aptem_views import (  # noqa: F401 - plan_pickers stays the patch point
    picker_aptem_groups,
    picker_aptem_learners,
    picker_aptem_programmes,
    picker_lms_groups,
    picker_training_plan,
)


from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("picker_sources",))
