"""Read-only preview of Aptem reviews against Curriculum's existing occurrences.

An imported review has no native occurrence number. A matching date is useful
evidence, but cannot establish that identity or authorize a later adoption.

The code now lives in ``coach_api/aptem_reconciliation/`` (reason codes, history
links, booking rows and the classification in application, the preview read in
infrastructure); this module re-exports it, and ``forward_attribute_writes``
keeps ``coach_api.aptem_review_reconciliation`` the one patch point.
"""

from __future__ import annotations

from collections import Counter, defaultdict  # noqa: F401 - compatibility exports
from datetime import date, datetime  # noqa: F401 - compatibility exports
from zoneinfo import ZoneInfo  # noqa: F401 - compatibility exports

from django.conf import settings  # noqa: F401 - compatibility exports
from django.db import connections  # noqa: F401 - compatibility exports

from curriculum_api import schema_gate  # noqa: F401 - compatibility exports
import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences  # noqa: F401 - compatibility exports
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules  # noqa: F401 - compatibility exports
import curriculum_api.review_management.domain.occurrence_identity as review_domain_occurrence_identity  # noqa: F401 - compatibility exports
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows  # noqa: F401 - compatibility exports
import curriculum_api.review_management.infrastructure.type_rows as review_infrastructure_type_rows  # noqa: F401 - compatibility exports
from learner_api.review_history import REVIEW_TYPES, _serialize_review  # noqa: F401 - compatibility exports

from coach_api.models import CoachCalendarEvent  # noqa: F401 - compatibility exports
from coach_api.aptem_reconciliation.application.reconciliation_codes import (  # noqa: F401 - compatibility exports
    FAMILIES,
    MCM,
    PR,
    REASON_CODES,
    REASON_DETAILS,
    SUMMARY_KEYS,
    _imported_date,
    _iso,
    _reason_code,
)
from coach_api.aptem_reconciliation.application.history_links import (  # noqa: F401 - compatibility exports
    _proven_history_links,
)
from coach_api.aptem_reconciliation.application.booking_rows import (  # noqa: F401 - compatibility exports
    _booking_payload,
    _identity_for_booking,
    _imported_booking_rows,
)
from coach_api.aptem_reconciliation.application.review_classification import (  # noqa: F401 - compatibility exports
    classify_aptem_review_preview,
)
from coach_api.aptem_reconciliation.infrastructure.reconciliation_preview import (  # noqa: F401 - compatibility exports
    build_aptem_review_reconciliation_preview,
)

from coach_api.ai_feedback.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("aptem_reconciliation",))
