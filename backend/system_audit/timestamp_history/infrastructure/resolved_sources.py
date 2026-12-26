"""Sources matched to their real tables, and the usable ones for one request."""

from __future__ import annotations

from system_audit.timestamp_history.infrastructure.registry import _registered, sources_for
from system_audit.timestamp_history.infrastructure.table_catalogue import (
    _same_database,
    table_columns,
)


class _Resolved:
    """A source whose column names have been matched to the real table."""

    def __init__(self, source, columns):
        self.source = source
        self.columns = columns
        registered = _registered(source.entity)
        self.key = [self.col(name) for name in (source.key or self._key_default(registered))]
        self.title = [self.col(name) for name in (source.title if source.title is not None else registered['title'])]
        self.title_join = source.title_join if source.title_join is not None else registered['title_join']
        self.fallback = [self.col(name) for name in (
            source.title_fallback if source.title_fallback is not None else registered['title_fallback'])]
        self.context = [self.col(name) for name in (source.context if source.context is not None else registered['context'])]

    def _key_default(self, registered):
        if self.source.entity == 'programme':
            from curriculum_api.catalogue.infrastructure import row_queries
            return (row_queries.programme_config_key_column(),)
        return registered['key']

    def col(self, name):
        """The real column, or '' when the table does not have it."""
        return self.columns.get(str(name or '').lower(), '') if name else ''

    @property
    def names_a_person(self):
        source = self.source
        columns = [source.creator, source.last_writer, source.archiver] + [actor for _, _, actor in source.extra]
        return any(self.col(column) for column in columns)

    @property
    def usable(self):
        stamps = [self.col(self.source.created), self.col(self.source.updated), self.col(self.source.deleted)]
        stamps += [self.col(column) for column, _, _ in self.source.extra]
        return bool(self.key) and all(self.key) and any(stamps)


def resolve(workspace='', entity=''):
    """The sources one request reads, matched to their real tables.

    Returns ``(resolved, unreadable)``: the usable ones, and the record types
    whose table lives behind a connection this statement cannot reach.
    """
    chosen = sources_for(workspace, entity)
    unreadable = []
    columns = table_columns(chosen)
    resolved = []
    for source in chosen:
        if source not in columns:
            continue
        if not _same_database(source.using):
            unreadable.append(source.entity)
            continue
        candidate = _Resolved(source, columns[source])
        if candidate.usable:
            resolved.append(candidate)
    return resolved, unreadable
