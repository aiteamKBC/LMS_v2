"""Who used the LMS: sessions, the pages they opened, and what they did.

This is the reading half of the audit story, for every workspace. ``Changes``
answers *what changed* by reading the revision logs the write helpers fill,
which means it can only ever see a save. It cannot see somebody open a coach's
caseload, search it and leave -- nothing about that touches a record, so nothing
about it is stored.

So the reading here is recorded rather than derived. The browser reports each
page it opens and the read actions taken on it (a search, a filter, an export, a
download), and those land in ``curriculum.activity_events``.

Why that table name
-------------------
The table was created for Curriculum Studio and now carries the whole LMS. It
keeps its name and its rows: renaming it would either lose the history already
in it or need a migration to move it, and the audit trail is the last place to
trade recorded history for a tidier name. What it gained is a ``workspace``
column -- see ``backend/sql/2026-09-20_activity_events_workspace.sql``. Until
that column exists the workspace is derived from the stored path on read, so the
page works either way and says which of the two it is doing.

Three things are deliberately NOT taken from the browser:

* **Who.** The actor is read from the session on the server. A client that names
  an email is ignored, because otherwise anybody could write anybody's name into
  the audit trail.
* **Which page.** ``path`` is resolved against ``system_audit.pages``, so the
  page name, the workspace and the record id in a detail route come from the
  server's own reading of the URL. The client only supplies the record's
  *title*, which is display text and is treated as such.
* **When, without limit.** A client stamp is accepted only when it is recent and
  not in the future; anything else falls back to the moment the server received
  it. ``recorded_at`` is always the server's own clock, so the two can be
  compared.

Nothing here writes to a business record and nothing here sits on the path of a
save. A failure to record activity must never fail the request that caused it.

This module is now a compatibility facade. The recording and reading code lives
in ``system_audit/activity_trail/{domain,application,infrastructure,api}/`` and
is re-exported here, so the URL modules, ``curriculum_api.catalogue.
infrastructure.activity`` and the tests keep using ``system_audit.activity``.
``forward_attribute_writes`` passes a patch on this module
(``activity_available``, ``workspace_column_available``, ``connection``,
``purge_expired_activity``...) on to the moved code. The CSRF exemption, the
session-derived actor and every read moved unchanged.
"""
from __future__ import annotations

import json  # noqa: F401 - activity stays the patch point
import logging  # noqa: F401 - activity stays the patch point
import re  # noqa: F401 - activity stays the patch point
import time  # noqa: F401 - activity stays the patch point
from datetime import datetime, timedelta, timezone  # noqa: F401 - activity stays the patch point

from django.db import connection, transaction  # noqa: F401 - activity stays the patch point
from django.http import JsonResponse  # noqa: F401 - activity stays the patch point
from django.views.decorators.cache import never_cache  # noqa: F401 - activity stays the patch point
from django.views.decorators.csrf import csrf_exempt  # noqa: F401 - activity stays the patch point
from django.views.decorators.http import require_GET, require_POST  # noqa: F401 - activity stays the patch point

from curriculum_api import quality  # noqa: F401 - activity stays the patch point
from curriculum_api import versioning  # noqa: F401 - activity stays the patch point
from curriculum_api.catalogue.domain import values as curriculum_values  # noqa: F401 - activity stays the patch point
from curriculum_api.catalogue.infrastructure import database_reads  # noqa: F401 - activity stays the patch point

from . import pages  # noqa: F401 - activity stays the patch point
from . import writes  # noqa: F401 - activity stays the patch point
from system_audit.activity_trail.domain.event_rules import (  # noqa: F401 - activity stays the patch point
    DEFAULT_PEOPLE_LIMIT,
    DEFAULT_PEOPLE_PAGE_SIZE,
    DEFAULT_WINDOW_DAYS,
    DETAIL_FIELDS,
    EVENT_KINDS,
    MAX_CLIENT_BACKDATE,
    MAX_EVENTS_PER_CALL,
    MAX_PEOPLE_PAGE_SIZE,
    MAX_PERSON_CHANGES,
    MAX_PERSON_EVENTS,
    MAX_TEXT,
    MAX_USER_AGENT,
    MAX_WINDOW_DAYS,
    NO_ROLE,
    READ_ACTION_KINDS,
    RETENTION_DAYS,
    _ID_PATTERN,
    clean,
    clean_detail,
    client_ip,
    parse_client_stamp,
    requested_workspace,
)
from system_audit.activity_trail.domain.page_workspaces import (  # noqa: F401 - activity stays the patch point
    derived_workspace,
    resolve_page,
    workspace_roots,
)
from system_audit.activity_trail.application.visit_timeline import (  # noqa: F401 - activity stays the patch point
    build_visits,
)
from system_audit.activity_trail.infrastructure.activity_store import (  # noqa: F401 - activity stays the patch point
    ACTIVITY_TABLE,
    PURGE_BATCH,
    PURGE_INTERVAL_SECONDS,
    PURGE_LOCK_KEY,
    PURGE_MAX_BATCHES,
    _AVAILABLE,
    _PURGE,
    _column_names,
    activity_available,
    purge_expired_activity,
    reset_availability,
    table,
    workspace_clause,
    workspace_column_available,
)
from system_audit.activity_trail.infrastructure.activity_reads import (  # noqa: F401 - activity stays the patch point
    _attach_workspaces,
    actor_role,
    read_account_events,
    read_person_changes,
    read_sign_ins,
)
from system_audit.activity_trail.api.record_views import (  # noqa: F401 - activity stays the patch point
    activity_record,
)
from system_audit.activity_trail.api.people_views import (  # noqa: F401 - activity stays the patch point
    activity_people,
    activity_person,
)

logger = logging.getLogger(__name__)


from .activity_trail.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("activity_trail",))
