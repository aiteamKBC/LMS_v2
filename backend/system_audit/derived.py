"""Changes read from the records' own timestamps, across the whole LMS.

The Changes feed has two readings. The revision log (``curriculum.record_revisions``)
is the real one: it names who saved, and what each field held before and after.
This is the other one, used only where the log does not exist. It reads the
``created_at`` / ``updated_at`` / ``deleted_at`` columns that tables keep anyway,
and it can therefore only ever say *that* a record moved and *when* -- never
what changed inside it, and who moved it only where the record itself says so.

It used to read six curriculum authoring tables and nothing else, which made a
system-wide Changes feed on such a database a curriculum feed with a different
heading. This module is the list of every table in the LMS that keeps honest
enough timestamps to be read this way, and one query that reads them all.

**What a timestamp can prove, and the word each one earns.**

* ``Created`` -- only from a column that is stamped once, when the row is
  inserted, and never again (``created`` below). A column that a later write can
  move is not evidence of creation.
* ``Edited`` -- a last-write stamp that differs from the creation stamp: the row
  existed at one moment and was written again at a later one.
* ``First recorded`` -- a last-write stamp with no creation stamp to compare it
  with, or an insert-time column that a later save may rewrite. The record was
  there at that moment; whether it was born then is not something the row says.
* ``Archived`` -- an archive stamp. Its reason column is a code the write
  handler used, never a person.

A NULL stamp produces nothing. A missing column produces nothing. Nothing here
is ever inferred from the absence of evidence.

**Who.** Only from a column on the row that records it, and only for the event
that column describes: ``creator`` for the creation, ``last_writer`` for the
most recent write, ``archiver`` for the archive. A value is shown as recorded;
it becomes an email -- and so filterable -- only when it is one. Nobody is ever
given the current user, and nothing is called "System" that the row does not
call that itself.

**Coverage.** A workspace is reported as covered only when at least one of its
sources was found in the database with the columns this reading needs. That is
decided from the catalogue on every read, never from this list: a source named
here whose table is absent from a deployment covers nothing there.

**Cost.** One ``UNION ALL`` with the window pushed into every branch, counted,
grouped and paged in SQL. Nothing is filtered or sliced in Python, so page 40
is as correct as page 1 and the totals agree with what is listed.

**Beside the revision log.** Where the log exists it is the authority, and this
reading only fills in what happened before it. Each record type's boundary is
the moment of its own first revision (``revision_boundaries``): a recovered
event is read only from strictly before it -- less a five-minute guard, see
``BOUNDARY_GUARD`` -- and the revision log from it onward. The two sets
cannot meet, so nothing is ever shown twice and nothing has to be
de-duplicated afterwards. A record type the log has never recorded
has no boundary, and is recovered for the whole window. ``read_hybrid`` reads
both as one feed, filtered, counted and paged together.

The code now lives in ``system_audit/timestamp_history/{domain,application,infrastructure}/``;
this module re-exports every moved name and stays the import and patch point.
"""

from __future__ import annotations

import logging  # noqa: F401 - derived.py stays the patch point
from dataclasses import dataclass  # noqa: F401 - derived.py stays the patch point
from datetime import timedelta  # noqa: F401 - derived.py stays the patch point

from django.conf import settings  # noqa: F401 - derived.py stays the patch point
from django.db import connection  # noqa: F401 - derived.py stays the patch point
from system_audit.timestamp_history.domain.source_catalogue import (  # noqa: F401 - derived.py stays the patch point
    CURRICULUM_SCHEMA,
    CURRICULUM_SOURCES,
    DERIVED_AUDIT_SOURCES,
    DerivedSource,
    LMS_SOURCES,
    NOT_DERIVABLE,
    UNIT,
    _CURRICULUM_ARCHIVE,
    _ENROLMENT_STAMPED,
    _STAMPED,
    _source,
)
from system_audit.timestamp_history.domain.sql_text import (  # noqa: F401 - derived.py stays the patch point
    _joined,
    _literal,
    _text,
    quote_ident,
)
from system_audit.timestamp_history.domain.feed_values import (  # noqa: F401 - derived.py stays the patch point
    BOUNDARY_GUARD,
    PROVENANCE_REVISION,
    PROVENANCE_TIMESTAMPS,
    _as_moment,
    outer_filters,
    split,
)
from system_audit.timestamp_history.infrastructure.registry import (  # noqa: F401 - derived.py stays the patch point
    _registered,
    _registry,
    sources_for,
    workspace_of,
)
from system_audit.timestamp_history.infrastructure.table_catalogue import (  # noqa: F401 - derived.py stays the patch point
    _BOUNDARY_CACHE,
    _COLUMNS_CACHE,
    _cache_key,
    _same_database,
    _sql_moment,
    _sqlite_columns,
    reset_catalogue,
    revision_boundaries,
    table_columns,
    table_ref,
)
from system_audit.timestamp_history.infrastructure.resolved_sources import (  # noqa: F401 - derived.py stays the patch point
    _Resolved,
    resolve,
)
from system_audit.timestamp_history.infrastructure.union_sql import (  # noqa: F401 - derived.py stays the patch point
    _branches,
    build_union,
)
from system_audit.timestamp_history.application.feeds import (  # noqa: F401 - derived.py stays the patch point
    coverage,
    read,
    read_hybrid,
)

logger = logging.getLogger(__name__)


from .timestamp_history.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("timestamp_history",))
