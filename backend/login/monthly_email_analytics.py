"""Monthly Learner Emails — read-only reporting for the Super Admin console.

    GET /login_api/admin/monthly-learner-emails/overview/
    GET /login_api/admin/monthly-learner-emails/deliveries/
    GET /login_api/admin/monthly-learner-emails/deliveries/export/
    GET /login_api/admin/monthly-learner-emails/unsubscribes/
    GET /login_api/admin/monthly-learner-emails/unsubscribes/export/

Ownership
---------
n8n sends the monthly learner email, records the open-tracking pixel and owns
the unsubscribe preferences (``automation.monthly_learner_email_*``). The LMS
only *reads* those tables and aggregates them. Nothing here sends mail, calls a
workflow or writes a row: every statement runs inside a transaction that is
switched to ``READ ONLY`` with a local statement timeout before the first query,
so even a mistaken write would be refused by PostgreSQL itself.

This is deliberately separate from ``platform_admin.email_log`` (the Email
Delivery page), which reports the LMS's own invitation and reset mail.

Reporting rules
---------------
* **Gmail acceptance is not inbox delivery.** ``status = 'sent'`` means the
  Gmail API accepted the message and returned a message id. Nothing records
  whether it reached an inbox.
* **An open is a tracking-pixel request, not confirmed reading.** Image proxies
  can load the pixel without a person, and blocked images hide real reads.
* **A failed row is not always final.** n8n retries a Gmail rejection (HTTP
  429) up to 3 attempts: 15 minutes after attempt 1, an hour after attempt 2.
  A ``failed`` row that still has ``next_attempt_at`` set and fewer than 3
  attempts is therefore a *scheduled retry* (outcome ``retry_scheduled``), not a
  final failure. Uncertain outcomes are never retried automatically and are
  reported on their own. Stored statuses are only read, never changed.
* **Only the successful sent attempt counts.** A delivery can have one tracking
  row per attempt; only the row whose ``delivery_id``, ``attempt_number``
  (= the log's ``attempt_count``) and ``claim_id`` all match the sent log row is
  joined. ``(delivery_id, attempt_number)`` is unique, so the join can never
  multiply a delivery.
* **Open rate denominator** is tracked sent deliveries. When a month has no
  tracked sent delivery the open metrics are ``null`` with a reason — never 0.
* **Current, not historical.** Programme, cohort and learner type come from the
  learner's *current* ``"Learner".learners`` row; unsubscribe state is the
  *current* preference table, which keeps no re-subscribe history. The recipient
  address is the historical one stored on the delivery, never the current email.
* **Unmapped history is kept.** The December 2026 delivery with no canonical
  learner id is reported as unmapped; no identity is invented for it.

Never selected: token hashes, claim ids, n8n execution ids, raw error text and
legacy enrolment ids.


This module is now a compatibility facade. The endpoints and their helpers live
in ``login/monthly_email_reporting/{domain,infrastructure,api}/`` and are
re-exported here, so ``login/urls.py`` and the tests keep using
``login.monthly_email_analytics``. ``forward_attribute_writes`` passes a patch
on this module (``read_only_cursor``, ``_fetch_all``, ``connections``,
``EXPORT_MAX_ROWS``...) on to the moved code. Every ``require_role`` gate and
the READ ONLY transaction moved unchanged.
"""
from __future__ import annotations

import csv  # noqa: F401 - monthly_email_analytics stays the patch point
import io  # noqa: F401 - monthly_email_analytics stays the patch point
import logging  # noqa: F401 - monthly_email_analytics stays the patch point
import re  # noqa: F401 - monthly_email_analytics stays the patch point
from contextlib import contextmanager  # noqa: F401 - monthly_email_analytics stays the patch point
from datetime import date  # noqa: F401 - monthly_email_analytics stays the patch point
from zoneinfo import ZoneInfo  # noqa: F401 - monthly_email_analytics stays the patch point

from django.db import DatabaseError, connections, transaction  # noqa: F401 - monthly_email_analytics stays the patch point
from django.http import HttpResponse, JsonResponse  # noqa: F401 - monthly_email_analytics stays the patch point
from django.utils import timezone  # noqa: F401 - monthly_email_analytics stays the patch point
from django.views.decorators.cache import never_cache  # noqa: F401 - monthly_email_analytics stays the patch point
from django.views.decorators.http import require_GET  # noqa: F401 - monthly_email_analytics stays the patch point

from curriculum_api.programme_name_sql import programme_name_sql  # noqa: F401 - monthly_email_analytics stays the patch point

from .models import ROLE_ADMIN  # noqa: F401 - monthly_email_analytics stays the patch point
from .permissions import require_role  # noqa: F401 - monthly_email_analytics stays the patch point
from login.monthly_email_reporting.domain.report_rules import (  # noqa: F401 - monthly_email_analytics stays the patch point
    BUSINESS_TZ,
    BadRequest,
    DEFAULT_PAGE_SIZE,
    DELIVERY_OUTCOMES,
    EXPORT_MAX_ROWS,
    FILTER_VALUE_PATTERN,
    IDENTITY_SOURCES,
    LEARNER_TYPES,
    MAX_PAGE_SIZE,
    MAX_SEARCH_LENGTH,
    MAX_SEND_ATTEMPTS,
    MONTH_PATTERN,
    OPEN_STATES,
    _choice,
    _free_value,
    _iso,
    _month_key,
    _rate,
    _search,
    campaign_status,
    paging,
    parse_month,
    shape_metrics,
    tracking_state,
)
from login.monthly_email_reporting.domain.csv_rules import (  # noqa: F401 - monthly_email_analytics stays the patch point
    OPEN_STATE_LABELS,
    OUTCOME_LABELS,
    _FORMULA_PREFIXES,
    _local,
    csv_safe,
)
from login.monthly_email_reporting.infrastructure.read_only_access import (  # noqa: F401 - monthly_email_analytics stays the patch point
    DB_ALIAS,
    STATEMENT_TIMEOUT_MS,
    _fetch_all,
    _fetch_one,
    read_only_cursor,
)
from login.monthly_email_reporting.infrastructure.report_queries import (  # noqa: F401 - monthly_email_analytics stays the patch point
    DELIVERY_SORTS,
    DELIVERY_SOURCE_SQL,
    METRICS_SELECT_SQL,
    UNSUBSCRIBE_SORTS,
    UNSUBSCRIBE_SOURCE_SQL,
    _filter_options,
    _ordering,
    _segment_filters,
    _where,
    delivery_filters,
    unsubscribe_filters,
)
from login.monthly_email_reporting.api.responses import (  # noqa: F401 - monthly_email_analytics stays the patch point
    _csv_response,
    _error,
    _guarded,
    _too_large,
)
from login.monthly_email_reporting.api.overview_views import (  # noqa: F401 - monthly_email_analytics stays the patch point
    overview,
)
from login.monthly_email_reporting.api.delivery_views import (  # noqa: F401 - monthly_email_analytics stays the patch point
    _delivery_json,
    _delivery_rows,
    deliveries,
    deliveries_export,
)
from login.monthly_email_reporting.api.unsubscribe_views import (  # noqa: F401 - monthly_email_analytics stays the patch point
    _unsubscribe_json,
    _unsubscribe_rows,
    unsubscribes,
    unsubscribes_export,
)

logger = logging.getLogger(__name__)


from .monthly_email_reporting.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("monthly_email_reporting",))
