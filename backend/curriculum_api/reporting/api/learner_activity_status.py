"""Scoped display overrides and explicitly declared Activity Log time.

No attempt, answer, marking, KSB or raw Teams report write belongs here.
The audit keeps the entire before row for recovery. GETs never provision schema.

The code now lives in ``curriculum_api/activity_status/`` (domain values, the
record store, the facts/enrichment/override use cases and the view); this module
re-exports it, and ``forward_attribute_writes`` keeps it the one patch point
(``query``, ``load_records``, ``datetime``, ``_accesses_of``...).
"""
import hashlib  # noqa: F401 - compatibility exports
import json  # noqa: F401 - compatibility exports
from collections import defaultdict  # noqa: F401 - compatibility exports
from datetime import date, datetime, timedelta, timezone  # noqa: F401 - compatibility exports
from math import isfinite  # noqa: F401 - compatibility exports

from django.core.serializers.json import DjangoJSONEncoder  # noqa: F401 - compatibility exports
from django.db import DatabaseError, IntegrityError, connection, transaction  # noqa: F401 - compatibility exports
from django.http import JsonResponse  # noqa: F401 - compatibility exports
from django.views.decorators.http import require_http_methods  # noqa: F401 - compatibility exports
from config.working_hours import UK, WORKING_DAY_START, WORKING_DAY_END, WORKING_WEEKDAYS, WORKING_HOURS_LABEL  # noqa: F401 - compatibility exports

from login.permissions import require_access, _accesses_of  # noqa: F401 - compatibility exports
from old_otjh.service import ServiceError  # noqa: F401 - compatibility exports
from learner_api.canonical_learning import allocations, counts_as_completed, input_activity_date  # noqa: F401 - compatibility exports
from learner_api.learner_coach_columns import owner_coach_sql  # noqa: F401 - compatibility exports
from learner_api.current_learning import source_payload_metadata  # noqa: F401 - compatibility exports
from ... import curriculum_names, schema_gate  # noqa: F401 - compatibility exports
from learner_api.active_users import _manual_claimed_seconds, _selected_timer_seconds  # noqa: F401 - compatibility exports
from learner_api.retake_timing import native_choices  # noqa: F401 - compatibility exports
from ...attendance.infrastructure import learner_activity_attendance as attendance  # noqa: F401 - compatibility exports
from ..infrastructure import open_month  # noqa: F401 - compatibility exports
from ...module_progress_metrics import completion_records, apply_ksb_metrics  # noqa: F401 - compatibility exports
from curriculum_api.activity_status.domain.activity_values import (  # noqa: F401 - compatibility exports
    component_reference,
    digest,
    encode,
)
from curriculum_api.activity_status.infrastructure.activity_store import (  # noqa: F401 - compatibility exports
    TABLES,
    load_records,
    lock,
    protected_months_reader,
    query,
    table,
)
from curriculum_api.activity_status.application.activity_facts import (  # noqa: F401 - compatibility exports
    allowed,
    earlier_progress,
    facts,
    protected_native_months,
    recorded_hour_rows,
    selected_native_seconds,
)
from curriculum_api.activity_status.application.activity_enrichment import (  # noqa: F401 - compatibility exports
    enrich,
)
from curriculum_api.activity_status.application.activity_dates import (  # noqa: F401 - compatibility exports
    interval,
    require_open_month,
    validate_date,
)
from curriculum_api.activity_status.api.activity_override import (  # noqa: F401 - compatibility exports
    resolve,
    save,
)
from curriculum_api.activity_status.api.activity_status_views import (  # noqa: F401 - compatibility exports
    activity_status,
)

from curriculum_api.activity_status.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("activity_status",))
