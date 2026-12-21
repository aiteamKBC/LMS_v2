"""Curriculum version history: capture.

Every save that changes a versioned record writes a revision holding the row as
it was saved plus a field-level diff against the previous one. Where the record
declares a version of its own -- a component's ``settings.version``, a module
reaching ``published`` -- that revision is also pinned as a named version.

Three rules shape everything below.

**A revision must never fail a save.** History is worth less than the content it
describes, so every entry point swallows its own failures and every read of the
history tables is guarded by a probe. Dropping the tables turns history off; it
does not turn saving off. See ``history_available``.

**Only real changes are recorded.** A save that rewrites a row to the values it
already held produces no revision. Without this the programme-tree save -- which
bulk-writes every component in a module on each run -- would bury the handful of
genuine edits under thousands of identical rows, and the diff between two
revisions would usually be empty.

**The actor comes from the request, not the row.** No curriculum table has an
author column. ``ActorMiddleware`` parks the signed-in account on a thread-local
for the life of the request so the write helpers, which never see the request,
can still name who saved.

This module is now a compatibility facade. The actor and audit context, the
request middleware and the write pipeline live in ``curriculum_api/revision_capture/``
and are re-exported at the end of this file, after the wrappers above that they
import. Callers, ``config/settings.py`` (``ActorMiddleware``) and the tests keep
using ``curriculum_api.versioning`` unchanged; ``forward_attribute_writes`` passes a
patch on this module (``history_available``, ``qualified``, ``trim_superseded``...)
on to the moved code.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlsplit

from django.db import DEFAULT_DB_ALIAS, DatabaseError, connection, connections, transaction

from . import schema_gate

logger = logging.getLogger(__name__)

from .reporting.domain.revision_contracts import REVISIONS_TABLE
from .reporting.domain.revision_contracts import VERSIONS_TABLE

# The authoring tables that carry material. Keyed by table name, because that is
# what the write helpers know about themselves.
#
# Every table whose rows a person authors belongs here. The ones a person never
# authors deliberately do not: the GOV.UK holiday mirror (england_holidays) is
# replicated, not edited, and the live-session attendance/artifact/recording
# tables are written by Microsoft Graph polling rather than by an author, so
# recording them would fill the history with machine traffic. `live_sessions`
# itself IS authored -- a person schedules it -- so it is here.
from .reporting.domain.revision_contracts import VERSIONED_TABLES

from .reporting.domain.revision_contracts import ENTITY_TYPES

# The columns a snapshot holds, per entity. Declaring them rather than taking
# whatever the caller happened to pass is what makes two write paths comparable:
# `authoring_upsert` hands over a full database row, while the programme-tree
# save hands over the payload it built, and those are not the same shape. A
# column absent from the source is stored as None, so alternating between the
# two paths cannot read as "field removed, field added" on every save.
#
# It also keeps the snapshot to the content that matters. `created_at` and
# `updated_at` move on every save and would defeat the only-real-changes rule;
# `is_programme_deleted` is bookkeeping, not material.
#
# Columns are named, never taken wholesale, which is also the allowlist that
# keeps credentials out of history: nothing here reaches a password, a token, a
# key or a session cookie, because no curriculum authoring table holds one and
# an unnamed column cannot arrive by accident. `live_session` is the one entity
# whose row touches an integration, so its Graph identifiers are named
# deliberately (they are the meeting's identity, and requirement 1 of the Teams
# invariants is that identity is traceable) while `join_url`, `web_link` and
# `meeting_options_url` are left out: those are the capability to enter a
# meeting, not a fact about it.
from .reporting.domain.revision_contracts import SNAPSHOT_COLUMNS

# The column whose value IS the entity's position among its siblings. A change
# to only this is a reorder, not an edit -- see ``resolve_action``.
from .reporting.domain.revision_contracts import ORDER_COLUMNS

# The column naming an entity's parent. A change to this is a move.
from .reporting.domain.revision_contracts import PARENT_COLUMNS

# Parsed rather than stored as text, so the diff can reach inside them. A
# component's material lives in settings_json, and "settings_json changed" would
# be the least useful thing this feature could say. They also arrive as a JSON
# string from one write path and as a parsed value from the other.
from .reporting.domain.revision_contracts import JSON_SNAPSHOT_COLUMNS

# Settings keys that behave the same way inside settings_json.
from .reporting.domain.revision_contracts import IGNORED_SETTING_KEYS

# A diff is read by a person, so long values are cut. The full value is always
# in the snapshot; the diff only has to say *that* it changed and roughly how.
from .reporting.domain.revision_contracts import DIFF_VALUE_LIMIT

# ------------------------------------------------------ what the log keeps
#
# The log answers "who changed what". It is not a second copy of the records,
# so each rule below removes something that answered nothing.

#: Identifiers and links Teams hands back after a push. The system fills them
#: in and nobody edits them, and a join link is a way into a meeting. The log
#: keeps one fact in their place: whether the component is linked to Teams.
from .reporting.domain.revision_contracts import TEAMS_SYSTEM_SETTING_KEYS
from .reporting.domain.revision_contracts import TEAMS_LINK_KEYS
from .reporting.domain.revision_contracts import TEAMS_LINK_MARKER
from .reporting.domain.revision_contracts import TEAMS_LINKED

#: Microsoft's own identifiers on a stored calendar, left out on the same rule.
from .reporting.domain.revision_contracts import SYSTEM_COLUMNS

#: Invite lists: a count and what moved, not every address on the list.
from .reporting.domain.revision_contracts import PEOPLE_LIST_FIELDS

#: Free text. The log records that it changed, never what it said: the record
#: itself holds the words, and a copy of every draft is what made rows heavy.
from .reporting.domain.revision_contracts import TEXT_COLUMNS
from .reporting.domain.revision_contracts import TEXT_SETTING_PATTERN
from .reporting.domain.revision_contracts import TEXT_CHANGED


# ---------------------------------------------------------------- metadata

# Metadata describes the write; it is never a second copy of the record, and it
# is never a channel for anything secret. Only these keys are stored, and the
# values are bounded -- see the note on SNAPSHOT_COLUMNS for the same rule
# applied to the snapshot itself.
from .reporting.domain.revision_contracts import METADATA_KEYS

from .reporting.domain.revision_contracts import METADATA_VALUE_LIMIT
from .reporting.domain.revision_contracts import METADATA_JSON_LIMIT


def safe_metadata(metadata):
    from .reporting.domain.snapshot_values import safe_metadata as implementation
    return implementation(
        metadata, METADATA_JSON_LIMIT=METADATA_JSON_LIMIT, METADATA_KEYS=METADATA_KEYS,
        METADATA_VALUE_LIMIT=METADATA_VALUE_LIMIT, clean=clean, json=json, jsonable=jsonable,
    )


# ------------------------------------------------------------------ helpers

def clean(value):
    from .reporting.domain.snapshot_values import clean as implementation
    return implementation(
        value,
    )


def qualified(table):
    from .reporting.infrastructure.revision_reads import qualified as implementation
    return implementation(
        table, connection=connection,
    )


_AVAILABLE = {}


def history_available():
    from .reporting.infrastructure.revision_reads import history_available as implementation
    return implementation(
        REVISIONS_TABLE=REVISIONS_TABLE, VERSIONS_TABLE=VERSIONS_TABLE, _AVAILABLE=_AVAILABLE,
        connection=connection,
    )


def reset_availability():
    from .reporting.infrastructure.revision_reads import reset_availability as implementation
    return implementation(
        _AVAILABLE=_AVAILABLE,
    )


def as_list(value):
    from .reporting.domain.snapshot_values import as_list as implementation
    return implementation(
        value, clean=clean, json=json,
    )


def as_dict(value):
    from .reporting.domain.snapshot_values import as_dict as implementation
    return implementation(
        value, clean=clean, json=json,
    )


def jsonable(value):
    from .reporting.domain.snapshot_values import jsonable as implementation
    return implementation(
        value, Decimal=Decimal, date=date, datetime=datetime, jsonable=jsonable,
    )


def parse_json_column(value):
    from .reporting.domain.snapshot_values import parse_json_column as implementation
    return implementation(
        value, clean=clean, json=json,
    )


def strip_credentials(value):
    from .reporting.domain.snapshot_values import strip_credentials as implementation
    return implementation(
        value, strip_credentials=strip_credentials,
    )


#: Columns whose value must never reach history, per entity type, registered by
#: ``system_audit.writes``. Curriculum's own tables register none: no authoring
#: table holds a personal detail, and the ``SNAPSHOT_COLUMNS`` allowlist above
#: already keeps out anything not named.
#:
#: A redacted column is not simply dropped. Dropping it would make an edit to it
#: invisible, and "this field changed, by this person, at this time" is exactly
#: what an audit of a sensitive field is for. So the value is replaced by a
#: digest of itself: the same value digests the same way and records no change,
#: a different one records a change, and neither digest can be read back into
#: the value it stands for.
from .reporting.domain.revision_contracts import REDACTED_COLUMNS

from .reporting.domain.revision_contracts import REDACTED_PREFIX


def redacted(value):
    from .reporting.domain.snapshot_values import redacted as implementation
    return implementation(
        value, REDACTED_PREFIX=REDACTED_PREFIX, hashlib=hashlib, json=json, jsonable=jsonable,
    )


def audit_display_value(entity_type, field, value):
    from .reporting.domain.snapshot_values import audit_display_value as implementation
    return implementation(
        entity_type, field, value, REDACTED_COLUMNS=REDACTED_COLUMNS, REDACTED_PREFIX=REDACTED_PREFIX,
        strip_credentials=strip_credentials,
    )


def build_snapshot(entity_type, row):
    from .reporting.domain.snapshot_values import build_snapshot as implementation
    return implementation(
        entity_type, row, JSON_SNAPSHOT_COLUMNS=JSON_SNAPSHOT_COLUMNS,
        REDACTED_COLUMNS=REDACTED_COLUMNS, SNAPSHOT_COLUMNS=SNAPSHOT_COLUMNS,
        SYSTEM_COLUMNS=SYSTEM_COLUMNS, jsonable=jsonable, logged_settings=logged_settings,
        parse_json_column=parse_json_column, redacted=redacted, strip_credentials=strip_credentials,
    )


def logged_settings(settings):
    from .reporting.domain.snapshot_values import logged_settings as implementation
    return implementation(
        settings, TEAMS_LINKED=TEAMS_LINKED, TEAMS_LINK_KEYS=TEAMS_LINK_KEYS,
        TEAMS_LINK_MARKER=TEAMS_LINK_MARKER, TEAMS_SYSTEM_SETTING_KEYS=TEAMS_SYSTEM_SETTING_KEYS,
    )


def logged_view(entity_type, snapshot):
    from .reporting.domain.snapshot_values import logged_view as implementation
    return implementation(
        entity_type, snapshot, SYSTEM_COLUMNS=SYSTEM_COLUMNS, logged_settings=logged_settings,
    )


def short(value):
    from .reporting.domain.snapshot_values import short as implementation
    return implementation(
        value, DIFF_VALUE_LIMIT=DIFF_VALUE_LIMIT, json=json,
    )


def diff_snapshots(previous, current):
    from .reporting.domain.snapshot_changes import diff_snapshots as implementation
    return implementation(
        previous, current, change_entry=change_entry, diff_settings=diff_settings,
    )


def people_in(value):
    from .reporting.domain.snapshot_changes import people_in as implementation
    return implementation(
        value, clean=clean, parse_json_column=parse_json_column,
    )


def is_text_field(field, before, after):
    from .reporting.domain.snapshot_changes import is_text_field as implementation
    return implementation(
        field, before, after, DIFF_VALUE_LIMIT=DIFF_VALUE_LIMIT, TEXT_COLUMNS=TEXT_COLUMNS,
        TEXT_SETTING_PATTERN=TEXT_SETTING_PATTERN,
    )


def change_entry(field, before, after):
    from .reporting.domain.snapshot_changes import change_entry as implementation
    return implementation(
        field, before, after, PEOPLE_LIST_FIELDS=PEOPLE_LIST_FIELDS, TEXT_CHANGED=TEXT_CHANGED,
        is_text_field=is_text_field, people_in=people_in, short=short,
    )


def merge_changes(earlier, later):
    from .reporting.domain.snapshot_changes import merge_changes as implementation
    return implementation(
        earlier, later, clean=clean,
    )


def diff_settings(previous, current):
    from .reporting.domain.snapshot_changes import diff_settings as implementation
    return implementation(
        previous, current, IGNORED_SETTING_KEYS=IGNORED_SETTING_KEYS, change_entry=change_entry,
    )


# Where each entity's own title lives in its snapshot, and which column names
# its parent for the indexed ``parent_id`` column.
from .reporting.domain.revision_contracts import ENTITY_FACT_FIELDS


def snapshot_title(snapshot, columns, join=' '):
    from .reporting.domain.snapshot_context import snapshot_title as implementation
    return implementation(
        snapshot, columns, join, clean=clean,
    )


def entity_facts(entity_type, snapshot):
    from .reporting.domain.snapshot_context import entity_facts as implementation
    return implementation(
        entity_type, snapshot, ENTITY_FACT_FIELDS=ENTITY_FACT_FIELDS, as_dict=as_dict, clean=clean,
        snapshot_title=snapshot_title,
    )


# --------------------------------------------------------- parent context

# Under this key the snapshot carries the entity's ancestry AS IT WAS when the
# action happened -- ids together with the names those ids had at the time, so a
# programme renamed next year does not silently rewrite last year's history.
#
# Underscore-prefixed because the diff skips those keys: ancestry is context, and
# a component must not report "changed" because the programme above it was
# renamed. A move that really does change the entity's own parent still shows,
# because that is a change to the entity's own `week_id` / `programme_id` column.
from .reporting.domain.revision_contracts import CONTEXT_KEY

#: entity_type -> the snapshot columns that place a record, in reading order.
#: Registered by ``system_audit.writes`` for everything outside the curriculum,
#: whose ancestry is not a programme tree: a coaching meeting is placed by whose
#: it is, a learner by their programme, cohort and group.
#:
#: The curriculum's own entities are deliberately absent. Theirs is resolved
#: from the module table below, because a component's programme is not in the
#: component's own row.
from .reporting.domain.revision_contracts import ENTITY_CONTEXT_FIELDS


def context_for(entity_type, snapshot, ancestry):
    from .reporting.domain.snapshot_context import context_for as implementation
    return implementation(
        entity_type, snapshot, ancestry, ENTITY_CONTEXT_FIELDS=ENTITY_CONTEXT_FIELDS, clean=clean,
    )


def resolve_ancestry(module_ids):
    from .reporting.infrastructure.revision_reads import resolve_ancestry as implementation
    return implementation(
        module_ids, clean=clean, connection=connection, logger=logger, qualified=qualified,
    )


# 'recorded' is the first revision of a record that already existed before
# history was switched on: the state it was found in. It is deliberately not
# 'created', because nobody here created it and the log must not invent an
# origin for a record whose real one is unknown.
#
# An action is the business event; `source` is how it arrived. `auto-save` is
# never an action -- the event is still the edit -- and there is no action per
# handler. The file and recalculation entries below are here because each is a
# thing a reader asks about by name ("who replaced that PDF", "why did the end
# date move"), which a generic `updated` cannot answer.
from .reporting.domain.revision_contracts import ACTIONS

# Actions a caller may declare for itself through ``audit_context(action=...)``.
# Archive, restore, move and reorder are deliberately absent: those are read off
# the row's own diff, and a caller that could assert them could assert one that
# did not happen.
from .reporting.domain.revision_contracts import DECLARABLE_ACTIONS

# Where a component records the file attached to it, and the two settings keys
# that describe that file. Nothing here is the file's URL: an upload URL can
# carry a SAS token or a signature in its query string, and an append-only log is
# the last place one should land.
from .reporting.domain.revision_contracts import UPLOAD_NAME_FIELD
from .reporting.domain.revision_contracts import UPLOAD_NAME_KEY
from .reporting.domain.revision_contracts import UPLOAD_TYPE_KEY
from .reporting.domain.revision_contracts import UPLOAD_SIZE_KEY


def resolve_file_action(changes):
    from .reporting.domain.snapshot_changes import resolve_file_action as implementation
    return implementation(
        changes, UPLOAD_NAME_FIELD=UPLOAD_NAME_FIELD, clean=clean,
    )


def file_metadata(action, snapshot, previous_snapshot):
    from .reporting.domain.snapshot_changes import file_metadata as implementation
    return implementation(
        action, snapshot, previous_snapshot, UPLOAD_NAME_KEY=UPLOAD_NAME_KEY,
        UPLOAD_SIZE_KEY=UPLOAD_SIZE_KEY, UPLOAD_TYPE_KEY=UPLOAD_TYPE_KEY, as_dict=as_dict,
        safe_metadata=safe_metadata,
    )


# Entity types whose lifecycle is the normalised ``status`` column alone.
from .reporting.domain.revision_contracts import STATUS_LIFECYCLE_TYPES


def snapshot_archived(snapshot, entity_type=''):
    from .reporting.domain.snapshot_changes import snapshot_archived as implementation
    return implementation(
        snapshot, entity_type, STATUS_LIFECYCLE_TYPES=STATUS_LIFECYCLE_TYPES,
    )


def resolve_action(entity_type, snapshot, previous_row, changes):
    from .reporting.domain.snapshot_changes import resolve_action as implementation
    return implementation(
        entity_type, snapshot, previous_row, changes, ORDER_COLUMNS=ORDER_COLUMNS,
        PARENT_COLUMNS=PARENT_COLUMNS, resolve_file_action=resolve_file_action,
        snapshot_archived=snapshot_archived,
    )


# ------------------------------------------------------------------- writes

def latest_revisions(entity_type, entity_ids):
    from .reporting.infrastructure.revision_reads import latest_revisions as implementation
    return implementation(
        entity_type, entity_ids, REVISIONS_TABLE=REVISIONS_TABLE, as_dict=as_dict, clean=clean,
        connection=connection, metadata_columns_available=metadata_columns_available,
        qualified=qualified,
    )


# ------------------------------------------------------- the pending buffer


def looks_newly_created(item):
    from .reporting.domain.snapshot_changes import looks_newly_created as implementation
    return implementation(
        item, clean=clean, datetime=datetime,
    )


def strip_context(snapshot):
    from .reporting.domain.snapshot_changes import strip_context as implementation
    return implementation(
        snapshot,
    )


from .reporting.domain.revision_contracts import REVISION_COLUMNS

# Added by 2026-09-16_curriculum_record_revisions_audit_metadata.sql. Written
# only once that has run, so a deployment whose database is still on the old
# shape keeps recording rather than failing every save on a missing column.
from .reporting.domain.revision_contracts import METADATA_COLUMNS

from .reporting.domain.revision_contracts import JSON_REVISION_COLUMNS


def metadata_columns_available():
    from .reporting.infrastructure.revision_reads import metadata_columns_available as implementation
    return implementation(
        METADATA_COLUMNS=METADATA_COLUMNS, REVISIONS_TABLE=REVISIONS_TABLE, _AVAILABLE=_AVAILABLE,
        connection=connection,
    )


def module_publish_count(entity_id):
    from .reporting.infrastructure.revision_reads import module_publish_count as implementation
    return implementation(
        entity_id, VERSIONS_TABLE=VERSIONS_TABLE, connection=connection, qualified=qualified,
    )


# ----------------------------------------------- moved to revision_capture
#
# Imported last: these modules import the wrappers defined above from here.

from curriculum_api.revision_capture.domain.capture_rules import (  # noqa: E402,F401 - versioning stays the patch point
    ACTOR_INTEGRATION,
    ACTOR_JOB,
    ACTOR_SYSTEM,
    ACTOR_TYPES,
    ACTOR_USER,
    ALLOWED_SOURCES,
    CONTEXT_FIELDS,
    FULL_SNAPSHOT_ACTIONS,
    MERGEABLE_ACTIONS,
    MERGE_WINDOW,
    NO_ACTOR,
    SLIM_SNAPSHOT_KEYS,
    SOURCES,
    SYSTEM_ACTOR_NAME,
)
from curriculum_api.revision_capture.application.actor_context import (  # noqa: E402,F401 - versioning stays the patch point
    _local,
    account_actor,
    actor_type,
    attribute,
    audit_context,
    current_actor,
    current_context,
    current_source,
    discard_context,
    set_actor,
    set_source,
    source,
)
from curriculum_api.revision_capture.api.request_context import (  # noqa: E402,F401 - versioning stays the patch point
    ActorMiddleware,
    request_metadata,
    request_source,
)
from curriculum_api.revision_capture.application.revision_recording import (  # noqa: E402,F401 - versioning stays the patch point
    _flush,
    arm_flush,
    discard_pending,
    flush_pending,
    pending_buffer,
    pending_buffers,
    record_deleted_rows,
    record_rows,
)
from curriculum_api.revision_capture.application.revision_building import (  # noqa: E402,F401 - versioning stays the patch point
    _aware,
    build_revision,
    burst_target,
    merge_bursts,
)
from curriculum_api.revision_capture.infrastructure.revision_store import (  # noqa: E402,F401 - versioning stays the patch point
    insert_revisions,
    pin_versions,
    provision_history_tables,
    trim_superseded,
    version_label_for,
)

from .revision_capture.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("revision_capture",))
