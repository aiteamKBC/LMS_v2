"""Which records are audited, and which of their fields may be shown.

Every entry here is two decisions made deliberately and written down:

1. **What is collected.** The tuple is an allowlist. A column not named cannot
   reach the audit log, whatever a write path does later, so adding a column to
   a table does not quietly add it to the history of that table.

2. **What may be read back.** ``redact`` names the fields that record *that*
   they changed without recording *what to*. Those fields are stored as a digest
   of their own value, so an edit to a learner's date of birth still shows up as
   an edit to a learner's date of birth, by a named person, at a known time --
   and the date of birth itself is nowhere in the log.

The rule applied throughout: personal detail about a human being is redacted;
the operational facts of their enrolment are not. Somebody's programme, cohort,
status, dates and access level are what an audit is for. Their address, phone
number and national insurance number are not, and an audit log that copied them
would be a second, less-guarded copy of the very data it exists to protect.

Free-text notes and answers about learners are redacted too. The trail records
that they changed, not their sensitive contents. Operational status, ownership,
dates, scheduling and scores remain available as before/after values.

Left out of the allowlists entirely, rather than redacted, because they are a
capability rather than a fact: meeting join links and evidence image URLs. A
digest of a link is useless, and the link itself is a way in.

This module is now a compatibility facade over ``system_audit/registrations/``:
each app's registrations live in their own module there. Every moved name is
re-exported here, so the apps' ``ready()`` hooks and the tests keep working
unchanged. Tests patch ``register`` and ``register_model`` on this module, and
``forward_attribute_writes`` passes each patch on to the moved code.
"""

from __future__ import annotations

import logging

from .writes import attach_bulk_capture, register, register_model  # noqa: F401 - records stays the patch point

from system_audit.registrations.domain.record_rules import (  # noqa: F401 - records stays the patch point
    ROW_TIMESTAMPS,
)
from system_audit.registrations.infrastructure.enrolment_records import (  # noqa: F401 - records stays the patch point
    register_enrolment_journey_records,
    register_enrolment_records,
)
from system_audit.registrations.infrastructure.enrolment_wizard_records import (  # noqa: F401 - records stays the patch point
    register_enrolment_wizard_records,
)
from system_audit.registrations.infrastructure.coach_records import (  # noqa: F401 - records stays the patch point
    register_coach_records,
    register_coach_review_records,
    submission_audit_columns,
)
from system_audit.registrations.infrastructure.learner_records import (  # noqa: F401 - records stays the patch point
    register_learner_records,
)
from system_audit.registrations.infrastructure.audit_records import (  # noqa: F401 - records stays the patch point
    register_audit_records,
    register_manual_audit_records,
)
from system_audit.registrations.infrastructure.engagement_records import (  # noqa: F401 - records stays the patch point
    register_engagement_records,
)
from system_audit.registrations.infrastructure.quiz_records import (  # noqa: F401 - records stays the patch point
    register_quiz_records,
)
from system_audit.registrations.infrastructure.progress_review_records import (  # noqa: F401 - records stays the patch point
    register_progress_review_records,
)

logger = logging.getLogger(__name__)

from .records_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("registrations",))
