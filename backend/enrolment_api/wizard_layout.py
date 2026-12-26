"""The enrolment wizard's editable layout — what the wizard builder publishes.

    GET /enrolment_api/wizard-layout/           -> {layout, version, updatedAt, updatedBy}
    PUT /enrolment_api/wizard-layout/publish/   -> body {layout, baseVersion}; same shape back

Storage
-------
enrolment."Wizard_Form_Layouts" is append-only: every publish is a new row and
the newest row is the layout in force. Earlier rows are the audit trail of who
changed the form and when; nothing ever rewrites them.

The layout says where each built-in item of the wizard sits, whether it is
shown and whether it is required (the built-in items themselves are defined by
the frontend registry). Custom fields — added in the builder — get a real column
in the table of the step they were created on, so the answers are as queryable
as every other wizard answer:

    Personal Details   -> enrolment."Wizard_Personal_Details"
    ILR                -> enrolment."Wizard_Ilr_Learner_Details"
    Extended ILR       -> enrolment."Extended_ILR"
    CV/Job Description -> enrolment."Wizard_Cv_Job"
    PLR                -> enrolment."Wizard_Plr"
    Skills Radar       -> enrolment."Wizard_Skills_Radar"
    Welcome, Before You Begin, Inclusion, Policies, What Happens Now? -> a one-row-per-learner
        enrolment."Wizard_<Step>" table, created with the step's first custom field
    a step added in the builder -> its own enrolment."Wizard_Custom_<name>" table

Publishing runs the DDL (CREATE TABLE / ADD COLUMN ... IF NOT EXISTS) in the same
transaction as the new layout row, so a layout can never name a column that does
not exist. The server, never the client, chooses every table and column name, and
once a field has a column it keeps it: removing a field only hides it, so its
column and the answers in it survive and come back if the field is restored.
Nothing here ever drops a column or a table.

Answers reach those columns through project_custom_fields(), called from the
Extended ILR save in the same transaction as the rest of the wizard projection.

The code now lives in ``enrolment_api/wizard_form/`` (domain values and layout
normalization, the layout store, the custom-field projection and the two views);
this module re-exports it, and ``forward_attribute_writes`` keeps it the one
patch point (``connections``, ``current_layout``...).
"""
import json  # noqa: F401 - compatibility exports
import logging
import re  # noqa: F401 - compatibility exports
import secrets  # noqa: F401 - compatibility exports
from decimal import Decimal, InvalidOperation  # noqa: F401 - compatibility exports

from django.db import DatabaseError, connections, transaction  # noqa: F401 - compatibility exports
from django.http import JsonResponse  # noqa: F401 - compatibility exports
from django.views.decorators.csrf import csrf_exempt  # noqa: F401 - compatibility exports

from .auth import enrolment_login_required  # noqa: F401 - compatibility exports
from enrolment_api.wizard_form.domain.layout_values import (  # noqa: F401 - compatibility exports
    BUILTIN_KEY_RE,
    BUILTIN_STEP_LABELS,
    BUILTIN_STEP_TABLES,
    COLUMN_RE,
    COLUMN_TYPES,
    CUSTOM_KEY_RE,
    CUSTOM_STEP_RE,
    FIELD_TYPES,
    INDEX_RE,
    LayoutError,
    MAX_ITEMS_PER_STEP,
    MAX_LAYOUT_BYTES,
    MAX_OPTIONS,
    MAX_STEPS,
    MAX_TEXTS,
    MAX_TEXT_ANSWER,
    MAX_TEXT_LENGTH,
    PATH_RE,
    TABLE_RE,
    TEXT_KEY_RE,
    _q,
    _slug,
    custom_fields,
)
from enrolment_api.wizard_form.domain.layout_normalization import (  # noqa: F401 - compatibility exports
    _check_conditions,
    _clean_condition,
    _clean_options,
    _clean_text,
    _clean_texts,
    _normalize_custom,
    _restore_missing,
    _table_meta,
    normalize_layout,
)
from enrolment_api.wizard_form.infrastructure.layout_store import (  # noqa: F401 - compatibility exports
    CONN,
    LAYOUT_TABLE,
    _table_exists,
    apply_plan,
    current_layout,
    ensure_layout_table,
    read_current,
)
from enrolment_api.wizard_form.application.custom_field_projection import (  # noqa: F401 - compatibility exports
    _column_value,
    _is_shown,
    _read_path,
    project_custom_fields,
)
from enrolment_api.wizard_form.api.layout_views import (  # noqa: F401 - compatibility exports
    _actor,
    _error,
    _payload,
    publish_wizard_layout,
    wizard_layout,
)

logger = logging.getLogger(__name__)

from enrolment_api.wizard_form.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("wizard_form",))
