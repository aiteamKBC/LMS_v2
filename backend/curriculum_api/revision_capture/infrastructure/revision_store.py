"""Insert revisions, slim superseded snapshots, pin named versions and provision the history tables.

Moved from curriculum_api/versioning.py unchanged.
"""
import json
import logging

from curriculum_api import schema_gate
from curriculum_api.reporting.domain.revision_contracts import (
    ACTIONS,
    JSON_REVISION_COLUMNS,
    METADATA_COLUMNS,
    REVISIONS_TABLE,
    REVISION_COLUMNS,
    VERSIONS_TABLE,
)
from curriculum_api.revision_capture.domain.capture_rules import (
    FULL_SNAPSHOT_ACTIONS,
    SLIM_SNAPSHOT_KEYS,
)
from curriculum_api.versioning import (
    clean,
    metadata_columns_available,
    module_publish_count,
    qualified,
    reset_availability,
)
from django.db import DatabaseError, connection, transaction

logger = logging.getLogger('curriculum_api.versioning')


def trim_superseded(pending, inserted):
    """Keep one full copy per record: the newest. Never raises.

    The copy before it is only ever read to work out the next diff, which now
    reads the new row instead. What stays on it is where the record sat.
    """
    if connection.vendor != 'postgresql' or not inserted:
        return
    ids = [
        entry['previous']['id'] for entry in pending
        if entry.get('previous') and (entry['entity_type'], entry['entity_id']) in inserted
    ]
    if not ids:
        return
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                f'update {qualified(REVISIONS_TABLE)} r set snapshot = coalesce(('
                'select jsonb_object_agg(key, value) from jsonb_each(r.snapshot) where key = any(%s)'
                "), '{}'::jsonb) "
                'where r.id = any(%s) and r.action <> all(%s) '
                f'and not exists (select 1 from {qualified(VERSIONS_TABLE)} v where v.revision_id = r.id)',
                [list(SLIM_SNAPSHOT_KEYS), ids, list(FULL_SNAPSHOT_ACTIONS)],
            )
    except Exception:
        logger.warning('Could not trim superseded revision snapshots.', exc_info=True)


def insert_revisions(pending):
    """Insert the revisions and return their ids, keyed by (entity type, entity id).

    Keyed by the pair, not by the id alone: a module and its ``module_details``
    row are two entities that share ``module_catalogue_id``, so an id-keyed map
    would hand one of them the other's revision.

    ``on conflict do nothing`` covers the one race this has: two requests saving
    the same record at once compute the same ``revision_no``. The loser drops
    its revision rather than failing, which is the right trade — the winner's
    row already records that the content changed.
    """
    # The single point every application revision passes through. An action
    # outside ACTIONS has no label, no tone and no meaning on the trail -- the
    # 2,599 `create` / `update` rows written straight into this table by one-off
    # scripts render as "Create" beside a real "Created" -- so one is refused
    # here, loudly, rather than stored as history nobody can read.
    canonical = [item for item in pending if item.get('action') in ACTIONS]
    for item in pending:
        if item.get('action') not in ACTIONS:
            logger.error(
                'Refused a %s revision with non-canonical action %r.',
                item.get('entity_type'), item.get('action'),
            )
    pending = canonical
    if not pending:
        return {}
    columns = REVISION_COLUMNS + (METADATA_COLUMNS if metadata_columns_available() else ())
    placeholder = f'({", ".join(["%s"] * len(columns))})'
    values = []
    for item in pending:
        for column in columns:
            value = item[column]
            values.append(json.dumps(value, ensure_ascii=False) if column in JSON_REVISION_COLUMNS else value)
    query = (
        f'insert into {qualified(REVISIONS_TABLE)} ({", ".join(columns)}) values '
        f'{", ".join([placeholder] * len(pending))} '
        f'on conflict (entity_type, entity_id, revision_no) do nothing '
        f'returning id, entity_type, entity_id'
    )
    with connection.cursor() as cursor:
        cursor.execute(query, values)
        return {
            (clean(entity_type), clean(entity_id)): revision_id
            for revision_id, entity_type, entity_id in cursor.fetchall()
        }


@transaction.atomic
def pin_versions(entity_type, pending, inserted, actor):
    """Name the revisions the author declared a version of.

    A component says so by moving ``settings.version``; a module has no label of
    its own, so reaching ``published`` cuts one and it is numbered by how many
    times that has happened. A week declares nothing and is history-only — which
    is the honest answer, not an omission.
    """
    if not inserted:
        return
    rows = []
    for item in pending:
        revision_id = inserted.get((entity_type, item['entity_id']))
        if not revision_id:
            continue
        label = version_label_for(entity_type, item)
        if not label:
            continue
        rows.append((
            entity_type, item['entity_id'], label, revision_id,
            item['content_status'], actor['email'], actor['name'],
        ))
    if not rows:
        return
    # Validate imported/restored ID maps as well as IDs just returned by INSERT.
    # Lock the referenced identities until the versions have been written.
    ids = sorted({row[3] for row in rows})
    with connection.cursor() as cursor:
        cursor.execute(
            f'select id, entity_type, entity_id from {qualified(REVISIONS_TABLE)} '
            f'where id in ({", ".join(["%s"] * len(ids))})'
            + (' for key share' if connection.vendor == 'postgresql' else ''), ids,
        )
        identities = {row[0]: (row[1], row[2]) for row in cursor.fetchall()}
    if any(identities.get(row[3]) != (row[0], row[1]) for row in rows):
        raise ValueError('A version must reference a revision of the same entity.')
    placeholder = '(%s, %s, %s, %s, %s, %s, %s)'
    query = (
        f'insert into {qualified(VERSIONS_TABLE)} '
        f'(entity_type, entity_id, version_label, revision_id, content_status, actor_email, actor_name) values '
        f'{", ".join([placeholder] * len(rows))} '
        f'on conflict (entity_type, entity_id, version_label) do nothing'
    )
    with connection.cursor() as cursor:
        cursor.execute(query, [value for row in rows for value in row])


def version_label_for(entity_type, item):
    previous = item.get('previous') or {}
    if entity_type == 'component':
        label = clean(item.get('version_label'))
        # Cut on the label the author typed, and only when it moved. The first
        # revision counts as a move: 0.1 is a version, it just happens to be the
        # first one.
        if label and label != clean(previous.get('version_label')):
            return label[:32]
        return ''
    if entity_type == 'module':
        status = clean(item.get('content_status')).lower()
        was = clean(previous.get('content_status')).lower()
        if status == 'published' and status != was:
            return f'v{module_publish_count(item["entity_id"]) + 1}'[:32]
    return ''


def provision_history_tables():
    """Create the history tables. Local/test only — production runs the SQL file.

    Mirrors ``backend/sql/2026-09-09_curriculum_record_versions.sql``; keep the
    two in step.
    """
    if not schema_gate.runtime_bootstrap_allowed():
        return False
    json_type = 'jsonb' if connection.vendor == 'postgresql' else 'text'
    serial = 'bigserial primary key' if connection.vendor == 'postgresql' else 'integer primary key autoincrement'
    stamp = 'timestamptz not null default now()' if connection.vendor == 'postgresql' else 'timestamp not null default current_timestamp'
    try:
        with connection.cursor() as cursor:
            if connection.vendor == 'postgresql':
                cursor.execute('create schema if not exists "curriculum"')
            cursor.execute(f'''
                create table if not exists {qualified(REVISIONS_TABLE)} (
                    id {serial},
                    entity_type varchar(32) not null,
                    entity_id varchar(128) not null,
                    revision_no integer not null,
                    action varchar(16) not null,
                    module_catalogue_id varchar(128) not null default '',
                    parent_id varchar(128) not null default '',
                    title text not null default '',
                    version_label varchar(32) not null default '',
                    content_status varchar(64) not null default '',
                    snapshot {json_type} not null,
                    changed_fields {json_type} not null default '[]',
                    actor_email varchar(255) not null default '',
                    actor_name varchar(255) not null default '',
                    reason varchar(255) not null default '',
                    actor_type varchar(32) not null default '',
                    triggered_by_email varchar(255) not null default '',
                    triggered_by_name varchar(255) not null default '',
                    source varchar(64) not null default '',
                    metadata {json_type} not null default '{{}}',
                    created_at {stamp},
                    unique (entity_type, entity_id, revision_no)
                )
            ''')
            # A database provisioned before Phase 2 has the table but not the
            # columns. Existing names are read first rather than relying on a
            # failed ALTER: in Postgres a raised statement aborts the whole
            # transaction, which would take the rest of this provisioning with
            # it. One ALTER at a time, because sqlite adds one column per
            # statement.
            if connection.vendor == 'postgresql':
                cursor.execute(
                    'select column_name from information_schema.columns '
                    'where table_schema = %s and table_name = %s',
                    ['curriculum', REVISIONS_TABLE],
                )
            else:
                cursor.execute(f'pragma table_info("{REVISIONS_TABLE}")')
            rows = cursor.fetchall()
            existing = {row[0] if connection.vendor == 'postgresql' else row[1] for row in rows}
            for column, ddl in (
                ('actor_type', "varchar(32) not null default ''"),
                ('triggered_by_email', "varchar(255) not null default ''"),
                ('triggered_by_name', "varchar(255) not null default ''"),
                ('source', "varchar(64) not null default ''"),
                ('metadata', f"{json_type} not null default '{{}}'"),
            ):
                if column not in existing:
                    cursor.execute(f'alter table {qualified(REVISIONS_TABLE)} add column {column} {ddl}')
            cursor.execute(f'''
                create table if not exists {qualified(VERSIONS_TABLE)} (
                    id {serial},
                    entity_type varchar(32) not null,
                    entity_id varchar(128) not null,
                    version_label varchar(32) not null,
                    revision_id bigint not null,
                    content_status varchar(64) not null default '',
                    note text not null default '',
                    actor_email varchar(255) not null default '',
                    actor_name varchar(255) not null default '',
                    created_at {stamp},
                    unique (entity_type, entity_id, version_label)
                )
            ''')
            cursor.execute(
                f'create index if not exists record_revisions_entity_idx on {qualified(REVISIONS_TABLE)} '
                f'(entity_type, entity_id, revision_no desc)'
            )
            cursor.execute(
                f'create index if not exists record_revisions_module_idx on {qualified(REVISIONS_TABLE)} '
                f'(module_catalogue_id, created_at desc)'
            )
            cursor.execute(
                f'create index if not exists record_revisions_created_idx on {qualified(REVISIONS_TABLE)} (created_at desc)'
            )
            # The three filters the audit trail offers over its date window.
            cursor.execute(
                f'create index if not exists record_revisions_actor_created_idx on {qualified(REVISIONS_TABLE)} '
                f'(actor_email, created_at desc)'
            )
            cursor.execute(
                f'create index if not exists record_revisions_type_created_idx on {qualified(REVISIONS_TABLE)} '
                f'(entity_type, created_at desc)'
            )
            cursor.execute(
                f'create index if not exists record_revisions_source_created_idx on {qualified(REVISIONS_TABLE)} '
                f"(source, created_at desc)"
            )
            cursor.execute(
                f'create index if not exists record_versions_entity_idx on {qualified(VERSIONS_TABLE)} '
                f'(entity_type, entity_id, created_at desc)'
            )
    except DatabaseError:
        logger.warning('Could not provision curriculum history tables.', exc_info=True)
        return False
    reset_availability()
    return True
