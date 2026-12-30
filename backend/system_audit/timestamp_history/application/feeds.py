"""The derived feed, the revision log with its history as one feed, and the coverage behind them."""

from __future__ import annotations

from system_audit.timestamp_history.domain.feed_values import (
    PROVENANCE_REVISION,
    PROVENANCE_TIMESTAMPS,
    outer_filters,
)
from system_audit.timestamp_history.domain.source_catalogue import DERIVED_AUDIT_SOURCES
from system_audit.timestamp_history.domain.sql_text import _literal, quote_ident
from system_audit.timestamp_history.infrastructure.registry import workspace_of
from system_audit.timestamp_history.infrastructure.resolved_sources import _Resolved, resolve
from system_audit.timestamp_history.infrastructure.table_catalogue import (
    _same_database,
    revision_boundaries,
    table_columns,
)
from system_audit.timestamp_history.infrastructure.union_sql import build_union


def read(*, since, workspace='', entity='', action='', search='', actor='', limit=50, page=1):
    """The derived feed for one request, paged in SQL.

    Returns the page's rows, the window's totals, and the coverage that backs
    them: which workspaces were actually read, which sources could not be.
    """
    resolved, unreadable = resolve(workspace, entity)

    empty = {
        'rows': [], 'total': 0, 'page': 1, 'pages': 1, 'action_counts': {}, 'entity_counts': {},
        'actors': [], 'read': [], 'unreadable': unreadable,
    }
    if not resolved:
        return empty

    union, params = build_union(resolved, since)
    where, filter_params = outer_filters(action, search, actor)
    from curriculum_api.catalogue.infrastructure import database_reads

    grouped = database_reads.fetch_all(
        f'select action, entity, count(*) as total from ({union}) e{where} group by action, entity',
        params + filter_params,
    )
    action_counts, entity_counts, total = {}, {}, 0
    for row in grouped:
        count = int(row.get('total') or 0)
        total += count
        action_counts[row['action']] = action_counts.get(row['action'], 0) + count
        entity_counts[row['entity']] = entity_counts.get(row['entity'], 0) + count

    pages = max(1, -(-total // limit))
    page = min(max(1, page), pages)
    offset = (page - 1) * limit
    rows = database_reads.fetch_all(
        f'select * from ({union}) e{where} '
        f'order by at desc, entity, origin, entity_id, action limit {int(limit)} offset {int(offset)}',
        params + filter_params,
    )
    actors = database_reads.fetch_all(
        f'select lower(actor) as email, max(actor) as name, count(*) as changes from ({union}) e '
        "where actor like '%%@%%' group by lower(actor) order by count(*) desc limit 100",
        params,
    )
    return {
        'rows': rows,
        'total': total,
        'page': page,
        'pages': pages,
        'action_counts': action_counts,
        'entity_counts': entity_counts,
        'actors': actors,
        'read': [item.source for item in resolved],
        'unreadable': unreadable,
    }


def read_hybrid(*, since, revision_table, revision_where, revision_params, revision_columns=('id',),
                recover=True, workspace='', entity='', action='', search='', actor='', limit=50, page=1):
    """The revision log and the history before it, as one feed.

    ``revision_where`` is the revision trail's own filter, already narrowed by
    window, workspace, record type, action, author and search. The recovered
    half is narrowed by the same request, and each of its sources stops at its
    record type's first revision. Both are then one UNION, and everything a
    reader sees -- the total, the counts, the order and the page -- is taken
    from that one set, so page 40 is page 40 of the whole feed, not of either
    half.

    A revision row carries into the UNION only what sorting, filtering and
    counting need. The page's revisions are joined back in full by id inside
    the same statement, their ``revision_columns`` prefixed ``rev_`` -- one
    round trip, not one per page and another for the rows.

    ``recover=False`` reads the log alone: for a filter the timestamps cannot
    answer (a module's scope, an automated source), where adding them would
    show events the filter was asked to exclude.

    Ordering is ``at`` newest first, revisions before recovered events at the
    same instant, then fixed keys -- so a page never reshuffles between reads.
    """
    from curriculum_api.catalogue.infrastructure import database_reads

    resolved, unreadable = resolve(workspace, entity) if recover else ([], [])
    boundaries = revision_boundaries({item.source.entity for item in resolved}) if resolved else {}
    recovered_union, recovered_params = build_union(resolved, since, boundaries) if resolved else ('', [])

    revision_sql = (
        f'select {_literal(PROVENANCE_REVISION)} as provenance, id as revision_id, entity_type as entity, '
        "cast('' as text) as origin, entity_id, cast('' as text) as title, cast('' as text) as title_fallback, "
        "cast('' as text) as context, cast('' as text) as reason, cast('' as text) as via_parent, "
        f'action, created_at as at, actor_email as actor from {revision_table} where {revision_where}'
    )
    parts, params = [revision_sql], list(revision_params)
    recovered_sql, recovered_all_params = '', []
    if recovered_union:
        where, filter_params = outer_filters(action, search, actor)
        recovered_sql = (
            f'select {_literal(PROVENANCE_TIMESTAMPS)} as provenance, cast(0 as bigint) as revision_id, entity, '
            'origin, entity_id, title, title_fallback, context, reason, via_parent, action, at, actor '
            f'from ({recovered_union}) d{where}'
        )
        recovered_all_params = recovered_params + filter_params
        parts.append(recovered_sql)
        params += recovered_all_params
    combined = ' union all '.join(parts)

    grouped = database_reads.fetch_all(
        f'select provenance, action, entity, count(*) as total from ({combined}) e '
        'group by provenance, action, entity',
        params,
    )
    action_counts, entity_counts, provenance_counts, total = {}, {}, {}, 0
    for row in grouped:
        count = int(row.get('total') or 0)
        total += count
        action_counts[row['action']] = action_counts.get(row['action'], 0) + count
        entity_counts[row['entity']] = entity_counts.get(row['entity'], 0) + count
        provenance_counts[row['provenance']] = provenance_counts.get(row['provenance'], 0) + count

    pages = max(1, -(-total // limit))
    page = min(max(1, page), pages)
    offset = (page - 1) * limit
    order = 'at desc, provenance, revision_id desc, entity, origin, entity_id, action'
    # Page N of the whole feed can only hold rows from the newest
    # ``offset + limit`` of each half, so each half is cut there first, in its
    # own order, and the page is taken from what is left. Exactly the same page
    # as sorting everything -- the totals above are untouched -- but the log's
    # half walks its ``created_at`` index instead of sorting a million rows to
    # return fifty.
    reach = int(offset) + int(limit)
    halves = [f'select * from ({revision_sql} order by at desc, revision_id desc limit {reach}) rh']
    page_params = list(revision_params)
    if recovered_sql:
        halves.append(
            f'select * from ({recovered_sql} order by at desc, entity, origin, entity_id, action limit {reach}) th')
        page_params += recovered_all_params
    paged = ' union all '.join(halves)
    full = ', '.join(f'r.{quote_ident(column)} as {quote_ident("rev_" + column)}' for column in revision_columns)
    rows = database_reads.fetch_all(
        f'select p.*, {full} from ('
        f'select * from ({paged}) e order by {order} limit {int(limit)} offset {int(offset)}'
        f') p left join {revision_table} r on p.provenance = {_literal(PROVENANCE_REVISION)} '
        f'and r.id = p.revision_id order by {", ".join("p." + key for key in order.split(", "))}',
        page_params,
    ) if total else []

    # Only the tables that record a person at all can add one to the list.
    named = [item for item in resolved if item.names_a_person]
    actor_union, actor_params = build_union(named, since, boundaries) if named else ('', [])
    actors = database_reads.fetch_all(
        f'select lower(actor) as email, max(actor) as name, count(*) as changes from ({actor_union}) e '
        "where actor like '%%@%%' group by lower(actor) order by count(*) desc limit 100",
        actor_params,
    ) if actor_union else []
    return {
        'rows': rows,
        'total': total,
        'page': page,
        'pages': pages,
        'action_counts': action_counts,
        'entity_counts': entity_counts,
        'provenance_counts': provenance_counts,
        'recovered_actors': actors,
        'boundaries': boundaries,
        'read': [item.source for item in resolved],
        'unreadable': unreadable,
    }


def coverage():
    """Which workspaces this reading can speak for in this database.

    Decided from the catalogue: a workspace counts only when one of its tables
    is present with the columns this reading needs. Asked of every source, not
    only the ones a filtered request reads, so choosing "Coach" does not make
    the page claim the curriculum is uncovered.
    """
    columns = table_columns(DERIVED_AUDIT_SOURCES)
    covered = set()
    for source in DERIVED_AUDIT_SOURCES:
        if source in columns and _same_database(source.using) and _Resolved(source, columns[source]).usable:
            workspace = workspace_of(source)
            if workspace:
                covered.add(workspace)
    return sorted(covered)
