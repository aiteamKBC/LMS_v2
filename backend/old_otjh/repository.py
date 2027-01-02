"""Parameterized SQL only; reads never provision or copy source data.

The code now lives in ``old_otjh/previous_records/{domain,application,infrastructure}/``;
this module re-exports every moved name and stays the import and patch point.
``signature_owner`` stays here because a no-DB test executes it from this file's text.
"""
import base64  # noqa: F401 - repository.py stays the patch point
import hashlib  # noqa: F401 - repository.py stays the patch point
import json  # noqa: F401 - repository.py stays the patch point
import re  # noqa: F401 - repository.py stays the patch point
from datetime import date  # noqa: F401 - repository.py stays the patch point
from contextlib import contextmanager  # noqa: F401 - repository.py stays the patch point
from contextvars import ContextVar  # noqa: F401 - repository.py stays the patch point
from copy import deepcopy  # noqa: F401 - repository.py stays the patch point
from threading import RLock  # noqa: F401 - repository.py stays the patch point

from django.db import DatabaseError, connections, transaction  # noqa: F401 - repository.py stays the patch point

from audit_api.db_source import resolve  # noqa: F401 - repository.py stays the patch point
from learner_api.journal_sources import archived_document_reads  # noqa: F401 - repository.py stays the patch point
from old_otjh.previous_records.domain.record_tables import (  # noqa: F401 - repository.py stays the patch point
    CUTOFF,
    DB,
    DOCS,
    EVENTS,
    FINALIZATIONS,
    PROVISIONAL_ROWS,
    ROWS,
    SIGNOFFS,
    SOURCE_DB,
    TRANSITIONS,
    VERSION,
    programme_key,
)
from old_otjh.previous_records.domain.row_values import (  # noqa: F401 - repository.py stays the patch point
    _has_hours,
    _lms_marked_where,
    _lms_row_id,
    ksb_codes,
)
from old_otjh.previous_records.domain.demo_preview import (  # noqa: F401 - repository.py stays the patch point
    _demo_lms_rows,
)
from old_otjh.previous_records.infrastructure.query_transport import (  # noqa: F401 - repository.py stays the patch point
    _query_alias,
    _query_rows,
    _read_scope,
    atomic,
    query,
    request_read_scope,
    source_connection,
    source_query,
    studio_query_batch,
)
from old_otjh.previous_records.infrastructure.identity_reads import (  # noqa: F401 - repository.py stays the patch point
    coach_learners,
    entry_learner,
    historical_learner,
    linked_learners,
    staff,
    student,
)
from old_otjh.previous_records.infrastructure.transition_store import (  # noqa: F401 - repository.py stays the patch point
    create_transition,
    event,
    finalizations,
    pending_revisions,
    set_completed,
    signatures,
    source_months,
    transition,
)
from old_otjh.previous_records.infrastructure.provisional_reads import (  # noqa: F401 - repository.py stays the patch point
    _provisional_owner,
    provisional_month_totals,
    provisional_rows,
)
from old_otjh.previous_records.infrastructure.lms_projection import (  # noqa: F401 - repository.py stays the patch point
    lms_activity_month_totals,
    lms_activity_rows,
)
from old_otjh.previous_records.infrastructure.document_reads import (  # noqa: F401 - repository.py stays the patch point
    activity_row,
    document,
    source_documents,
)
from old_otjh.previous_records.infrastructure.programme_reads import (  # noqa: F401 - repository.py stays the patch point
    programme_dates,
    report_profile,
)
from old_otjh.previous_records.infrastructure.finalization_locks import (  # noqa: F401 - repository.py stays the patch point
    lock_finalization_scopes,
)
from old_otjh.previous_records.application.provisional_overlay import (  # noqa: F401 - repository.py stays the patch point
    _apply_provisional_rows,
)
from old_otjh.previous_records.application.month_ledger import (  # noqa: F401 - repository.py stays the patch point
    month_rows,
)
from old_otjh.previous_records.application.content_links import (  # noqa: F401 - repository.py stays the patch point
    activity_parts,
    content_review,
)
from old_otjh.previous_records.application.signoff_writes import (  # noqa: F401 - repository.py stays the patch point
    finalize,
    save_learner_signature,
    save_signature,
)


def signature_owner(file_id):
    rows = query(f'''SELECT t.learner_id, s.report_month, s.signer_role,
        s.signature_source_document_id AS file_id FROM {SIGNOFFS} s
        JOIN {TRANSITIONS} t ON s.learner_id=t.aptem_id::text
        AND (s.programme_key=('otjh-transition:' || t.learner_id::text)
             OR starts_with(s.programme_key,
                            'otjh-transition:' || t.learner_id::text || ':resign-archive:'))
        WHERE s.audit_version=%s AND s.signature_source_document_id=%s
        AND s.review_confirmed IS TRUE AND coalesce(s.signature_data,'')<>'' ''',
        [VERSION, file_id])
    # A bulk capture can belong to several months, but never several learners
    # or signing roles. The file endpoint still authorizes the owner and month.
    owners = {(row['learner_id'], row['signer_role']) for row in rows}
    return rows[0] if rows and len(owners) == 1 else None


from .previous_records.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("previous_records",))
