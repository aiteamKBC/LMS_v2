"""One SELECT per provable event, and every source's events as one UNION ALL statement."""

from __future__ import annotations

from system_audit.timestamp_history.domain.feed_values import BOUNDARY_GUARD, _as_moment
from system_audit.timestamp_history.domain.sql_text import _joined, _literal, _text, quote_ident
from system_audit.timestamp_history.infrastructure.table_catalogue import _sql_moment, table_ref


def _branches(resolved, since, until=None):
    """One SELECT per kind of event this table's stamps can prove.

    ``until`` is the record type's revision boundary: every event is read from
    strictly before it, whatever stamp it comes from.
    """
    source = resolved.source
    created = resolved.col(source.created)
    updated = resolved.col(source.updated)
    deleted = resolved.col(source.deleted)
    creator = resolved.col(source.creator)
    last_writer = resolved.col(source.last_writer)
    archiver = resolved.col(source.archiver)
    q = quote_ident

    key = ' || \':\' || '.join(f'cast({q(column)} as text)' for column in resolved.key)
    common = (
        f'{_literal(source.entity)} as entity, {_literal(source.schema + "." + source.table)} as origin, '
        f'{key} as entity_id, {_joined(resolved.title)} as title, {_joined(resolved.fallback)} as title_fallback, '
        f'{_joined(resolved.context)} as context, '
        f'{_text(resolved.col(source.reason))} as reason, {_text(resolved.col(source.via_parent))} as via_parent'
    )
    ref = table_ref(source)
    not_the_archive = f' and ({q(deleted)} is null or {q(updated)} <> {q(deleted)})' if deleted and updated else ''
    branches = []

    def branch(action, stamp, actor, where):
        actor_sql = f'cast({actor} as text)' if actor else 'cast(null as text)'
        before = f' and {q(stamp)} < %s' if until is not None else ''
        branches.append((
            f'select {common}, {_literal(action)} as action, {q(stamp)} as at, {actor_sql} as actor '
            f'from {ref} where {q(stamp)} >= %s{before}{where}',
            [since, _sql_moment(until)] if until is not None else [since],
        ))

    if created:
        # The creator, where the row names one. Otherwise its last writer --
        # but only when there has been no later write, because then the last
        # writer IS whoever created it.
        if creator:
            actor = q(creator)
        elif last_writer and updated:
            actor = f'case when {q(updated)} is null or {q(updated)} = {q(created)} then {q(last_writer)} end'
        else:
            actor = q(last_writer) if last_writer else ''
        branch(source.created_action, created, actor, '')
    if updated and created:
        # A second, later write -- not the insert itself, and not the archive.
        branch('updated', updated, q(last_writer) if last_writer else '',
               f' and {q(created)} is not null and {q(updated)} <> {q(created)}{not_the_archive}')
    if updated:
        # A last write with nothing to compare it with: present, origin unknown.
        branch('recorded', updated, q(last_writer) if last_writer else '',
               (f' and {q(created)} is null' if created else '') + not_the_archive)
    if deleted:
        branch('archived', deleted, q(archiver) if archiver else '', '')
    for column, action, actor_column in source.extra:
        stamp = resolved.col(column)
        if stamp:
            actor = resolved.col(actor_column)
            branch(action, stamp, q(actor) if actor else '', '')
    return branches


def build_union(resolved_sources, since, boundaries=None):
    """Every source's events in the window, as one statement.

    With ``boundaries`` each source stops ``BOUNDARY_GUARD`` before its record
    type's first revision, and a source whose revisions begin before the window opens is not read at
    all -- the log already covers every moment the request asks about.
    """
    parts, params = [], []
    for resolved in resolved_sources:
        until = (boundaries or {}).get(resolved.source.entity)
        if until is not None:
            until = until - BOUNDARY_GUARD
            if until <= _as_moment(since):
                continue
        for sql, branch_params in _branches(resolved, since, until):
            parts.append(sql)
            params.extend(branch_params)
    return ' union all '.join(parts), params
