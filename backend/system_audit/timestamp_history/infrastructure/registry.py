"""The revision registration behind each source: workspace, key and naming, and the sources one request reads."""

from __future__ import annotations

from system_audit.timestamp_history.domain.source_catalogue import DERIVED_AUDIT_SOURCES


def _registry():
    from curriculum_api import versioning
    from system_audit import writes
    return versioning, writes


def workspace_of(source):
    _, writes = _registry()
    return writes.workspace_for_entity(source.entity)


def _registered(entity):
    """The revision registration for one record type: key and naming."""
    versioning, _ = _registry()
    key = ''
    for config in versioning.VERSIONED_TABLES.values():
        if config.get('entity_type') == entity:
            key = config.get('key') or ''
            break
    facts = versioning.ENTITY_FACT_FIELDS.get(entity) or {}
    return {
        'key': (key,) if key else (),
        'title': tuple(facts.get('title') or ()),
        'title_join': facts.get('title_join') or ' ',
        'title_fallback': tuple(facts.get('title_fallback') or ()),
        'context': tuple(versioning.ENTITY_CONTEXT_FIELDS.get(entity) or ()),
    }


def sources_for(workspace='', entity=''):
    """The sources one request should read -- before anything is queried.

    Narrowed here rather than filtered afterwards, so a Coach-only feed does not
    pay for reading the curriculum's components.
    """
    chosen = []
    for source in DERIVED_AUDIT_SOURCES:
        if workspace and workspace != 'all' and workspace_of(source) != workspace:
            continue
        if entity and entity != 'all' and source.entity != entity:
            continue
        chosen.append(source)
    return chosen
