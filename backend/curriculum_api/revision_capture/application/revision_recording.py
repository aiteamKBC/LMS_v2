"""Buffer written rows per database alias and flush them into revisions when the transaction commits.

Moved from curriculum_api/versioning.py unchanged.
"""
import logging

from curriculum_api.reporting.domain.revision_contracts import VERSIONED_TABLES
from curriculum_api.revision_capture.application.actor_context import (
    _local,
    actor_type,
    attribute,
    current_actor,
    current_context,
    current_source,
)
from curriculum_api.revision_capture.application.revision_building import (
    build_revision,
    merge_bursts,
)
from curriculum_api.revision_capture.infrastructure.revision_store import (
    insert_revisions,
    pin_versions,
    trim_superseded,
)
from curriculum_api.versioning import (
    build_snapshot,
    clean,
    history_available,
    latest_revisions,
    qualified,
    resolve_ancestry,
)
from django.db import DEFAULT_DB_ALIAS, connections, transaction

logger = logging.getLogger('curriculum_api.versioning')


def record_rows(table, rows, *, reason='', deleted=False, using=None, before_rows=None):
    """Note what a write left behind, to be recorded when it commits. Never raises.

    Callers pass the rows their write returned, so this costs no extra read of
    the record itself.

    Nothing is written here. A single save touches the same row more than once --
    ``save_module_authoring_structure`` withdraws every week and component in the
    module and then writes them all straight back -- and recording each touch
    produced an archived/restored pair per child per save. On the live database
    that was 1.13 million of 1.15 million revisions: 98% of the history was the
    save cycle describing itself, and the 598 real edits were buried in it.

    So each row is buffered under its identity, last state wins, and the whole
    buffer is compared against the stored history once, when the transaction
    commits. A row that ends the save holding what it already held records
    nothing; a row that was withdrawn and put back unchanged records nothing; a
    row someone actually edited records one revision saying what they changed.

    ``deleted`` marks a row the write destroyed. The snapshot is what it held a
    moment before it went, because after the statement there is nothing left to
    read.
    """
    config = VERSIONED_TABLES.get(table)
    if not config or not rows:
        return
    try:
        entity_type = config['entity_type']
        key_column = config['key']
        alias = using or config.get('using') or DEFAULT_DB_ALIAS
        if entity_type == 'ksb_mapping':
            # RETURNING carries the canonical FK, not the code used as the
            # audit title. Resolve missing codes at capture time so history
            # retains what the mapping named when it was written.
            rows = list(rows)
            standard_ids = {row.get('standard_ksb_id') for row in rows
                            if row and row.get('standard_ksb_id') is not None
                            and not clean(row.get('ksb_code'))}
            if standard_ids:
                with connections[alias].cursor() as cursor:
                    placeholders = ','.join(['%s'] * len(standard_ids))
                    cursor.execute(
                        f'SELECT id, ksb_code FROM {qualified("ksb_standard_definitions")} '
                        f'WHERE id IN ({placeholders})', list(standard_ids))
                    codes = dict(cursor.fetchall())
                rows = [{**row, 'ksb_code': codes.get(row.get('standard_ksb_id'))}
                        if row and not clean(row.get('ksb_code'))
                        and row.get('standard_ksb_id') in codes else row for row in rows]
        before_by_id = {
            clean(row.get(key_column)): build_snapshot(entity_type, row)
            for row in (before_rows or [])
        }
        buffer = pending_buffer(alias)
        # Taken here, not at flush time. The flush can run after the request has
        # finished -- it waits for the commit -- and by then the thread-locals
        # have been cleared for the next request. Reading them late would credit
        # every deferred save to nobody, and would lose whichever
        # ``audit_context`` block the write actually happened inside.
        context = current_context()
        kind = actor_type()
        signed_in = current_actor()
        actor, triggered_by = attribute(kind, signed_in, context.get('triggered_by'))
        source_label = current_source()
        action_override = clean(context.get('action'))
        context_reason = clean(context.get('reason'))
        metadata = dict(context.get('metadata') or {})
        for row in rows:
            if not row:
                continue
            entity_id = clean(row.get(key_column))
            if not entity_id:
                continue
            prior_buffer = buffer.get((entity_type, entity_id), {})
            buffer[(entity_type, entity_id)] = {
                'entity_type': entity_type,
                'entity_id': entity_id,
                'snapshot': build_snapshot(entity_type, row),
                # Whether the row genuinely came into existence now, or merely
                # reached history for the first time. See ``build_revision``.
                'created_at': row.get('created_at'),
                'updated_at': row.get('updated_at'),
                'deleted': bool(deleted),
                'reason': context_reason or clean(reason),
                'source': source_label,
                'actor': actor,
                'actor_type': kind,
                'triggered_by': triggered_by,
                'metadata': metadata,
                'action_override': action_override,
                # Keep the first actual database state of a multi-write save.
                'before_snapshot': prior_buffer.get('before_snapshot', before_by_id.get(entity_id)),
            }
        arm_flush(alias)
    except Exception:
        # Deliberately broad: history is worth less than the content it records.
        logger.warning('Could not buffer curriculum revisions for %s.', table, exc_info=True)


def record_deleted_rows(table, rows, *, reason='', using=None):
    """Record rows a hard delete destroyed, from the rows the delete returned."""
    record_rows(table, rows, reason=reason or 'hard-delete', deleted=True, using=using)


def pending_buffers():
    """Every connection's buffer, keyed by database alias."""
    buffers = getattr(_local, 'pending', None)
    if buffers is None:
        buffers = {}
        _local.pending = buffers
    return buffers


def pending_buffer(alias=DEFAULT_DB_ALIAS):
    """The buffer for one connection.

    Kept per alias, not per thread. One request can write through more than one
    connection -- curriculum's tables on `default`, a learner's on `enrolment`
    -- and each becomes durable at its own commit. A single shared buffer would
    let whichever transaction committed first carry the other's rows out with
    it, so a revision could be recorded for a write that then rolled back. That
    is precisely the claim an audit log must never make.
    """
    return pending_buffers().setdefault(alias, {})


def discard_pending(alias=None):
    """Throw the buffer away. What a rolled-back transaction wrote never happened.

    With no alias, every connection's buffer goes -- which is what a test
    tearing down wants. With one, only that connection's.
    """
    if alias is None:
        _local.pending = {}
    else:
        pending_buffers().pop(alias, None)


def arm_flush(alias=DEFAULT_DB_ALIAS):
    """Arrange for the buffer to be recorded when the write becomes durable.

    Inside a transaction that is ``on_commit``: a rollback drops the callback and
    leaves the buffer to be discarded, so a mutation that failed cannot leave an
    audit record claiming it succeeded. Outside one the write is already
    committed, so there is nothing to wait for.

    Registered on every call rather than once behind a flag. A flag would have to
    be cleared by something, and the one thing that never runs after a rollback
    is the code that would clear it -- so a single rolled-back transaction would
    leave the flag set and silently drop every later save's history on that
    thread. ``flush_pending`` empties the buffer as it runs, so the extra
    callbacks cost one dictionary lookup each and do nothing.

    Registered against the connection the write actually went through. It used
    to ask `connection` -- always `default` -- whether a transaction was open,
    which is the right answer only while every audited write uses that one
    connection. A write on another alias inside its own `atomic()` block would
    have been reported as having no transaction at all, so its revision would
    have been written immediately and kept even if that transaction then rolled
    back.
    """
    alias = alias or DEFAULT_DB_ALIAS
    try:
        if transaction.get_connection(alias).in_atomic_block:
            transaction.on_commit(lambda: flush_pending(alias), using=alias)
            return
    except Exception:
        pass
    flush_pending(alias)


def flush_pending(alias=DEFAULT_DB_ALIAS):
    """Write one revision per entity the transaction actually changed. Never raises."""
    buffer = pending_buffers().pop(alias, None)
    if not buffer:
        return
    try:
        if not history_available():
            return
        # A nested atomic block is a SAVEPOINT, so a history write that fails
        # rolls back only itself and leaves the caller's transaction usable.
        # Without it the `except` below would swallow the error and hand back a
        # transaction Postgres has already marked as aborted, failing the save
        # at commit for a reason nothing in the traceback would explain.
        with transaction.atomic():
            _flush(list(buffer.values()))
    except Exception:
        logger.warning('Could not record curriculum revisions.', exc_info=True)


def _flush(items):
    by_type = {}
    for item in items:
        by_type.setdefault(item['entity_type'], []).append(item)

    previous_by_type = {
        entity_type: latest_revisions(entity_type, [item['entity_id'] for item in group])
        for entity_type, group in by_type.items()
    }
    ancestry = resolve_ancestry(
        item['snapshot'].get('module_catalogue_id') for item in items
    )

    pending = []
    for entity_type, group in by_type.items():
        previous_by_id = previous_by_type.get(entity_type) or {}
        for item in group:
            entry = build_revision(entity_type, item, previous_by_id, ancestry)
            if entry is not None:
                pending.append(entry)
    if not pending:
        return

    merged = merge_bursts(pending)
    pending = [item for item in pending if id(item) not in merged]
    if not pending:
        return

    inserted = insert_revisions(pending)
    trim_superseded(pending, inserted)
    for entity_type in by_type:
        rows = [item for item in pending if item['entity_type'] == entity_type]
        if rows:
            pin_versions(entity_type, rows, inserted, rows[0]['actor'])
