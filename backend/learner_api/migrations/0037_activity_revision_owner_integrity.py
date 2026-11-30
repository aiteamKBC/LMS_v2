"""Require an activity revision and its progress entry to have the same owner.

Additive schema only: existing snapshots, optional progress links and deletion
behaviour are preserved. Invalid historical links abort validation, never get
silently reassigned. There is no application startup hook or recurring scan.
"""
from django.db import migrations


PROGRESS = '"Learner".learner_progress_entries'
REVISIONS = '"Learner".learner_activity_revisions'
OWNER_KEY = 'learner_progress_id_learner_uniq'
OWNER_FK = 'learner_activity_revisions_progress_owner_fk'
INDEX_SQL = f'CREATE UNIQUE INDEX {OWNER_KEY} ON {PROGRESS} USING btree (id, learner_id)'
FK_DEFINITION = (
    f'FOREIGN KEY (progress_id, learner_id) REFERENCES {PROGRESS} '
    '(id, learner_id) ON UPDATE RESTRICT ON DELETE SET NULL (progress_id)'
)


def _normalise(value):
    return ' '.join(value.replace('"', '').replace('(', ' ( ').replace(')', ' ) ').split())


def _existing(cursor, relation, name, definition):
    cursor.execute('''SELECT pg_get_constraintdef(oid),convalidated
        FROM pg_constraint WHERE conrelid=to_regclass(%s) AND conname=%s''',
                   [relation, name])
    row = cursor.fetchone()
    if row and _normalise(row[0].removesuffix(' NOT VALID')) != _normalise(definition):
        raise RuntimeError(f'Unexpected definition for {name}; preserve it for review.')
    return row


def _owner_index(cursor):
    cursor.execute('''SELECT pg_get_indexdef(indexrelid),indisvalid
        FROM pg_index WHERE indexrelid=to_regclass(%s)''', [f'"Learner".{OWNER_KEY}'])
    row = cursor.fetchone()
    if row and (not row[1] or _normalise(row[0]) != _normalise(INDEX_SQL)):
        raise RuntimeError('Unexpected progress owner index; preserve it for review.')
    return row


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='60s'")
        cursor.execute('SELECT to_regclass(%s),to_regclass(%s)', [PROGRESS, REVISIONS])
        relations = cursor.fetchone()
        if not any(relations):
            return  # This installation has no externally managed learner ledger.
        if not all(relations):
            raise RuntimeError('Progress entries and activity revisions must both exist.')
        cursor.execute('SHOW server_version_num')
        if int(cursor.fetchone()[0]) < 150000:
            raise RuntimeError('PostgreSQL 15+ is required to clear only progress_id on deletion.')
        for relation, expected in (
            (PROGRESS, {'id': ('bigint', True), 'learner_id': ('bigint', True)}),
            (REVISIONS, {'progress_id': ('bigint', False), 'learner_id': ('bigint', True)}),
        ):
            cursor.execute('''SELECT attname,format_type(atttypid,atttypmod),attnotnull
                FROM pg_attribute WHERE attrelid=to_regclass(%s)
                  AND attname=ANY(%s) AND attnum>0 AND NOT attisdropped''',
                           [relation, list(expected)])
            actual = {name: (kind, required) for name, kind, required in cursor.fetchall()}
            if actual != expected:
                raise RuntimeError('Unexpected activity revision/progress identity column definitions.')
        key = _owner_index(cursor)
        foreign_key = _existing(cursor, REVISIONS, OWNER_FK, FK_DEFINITION)
        if not key:
            # PostgreSQL can reference this unique index directly. Creating it
            # uses a SHARE lock, allowing existing readers to continue; adding
            # a table UNIQUE constraint would require ACCESS EXCLUSIVE instead.
            cursor.execute(INDEX_SQL)
        if not foreign_key:
            cursor.execute(f'ALTER TABLE {REVISIONS} ADD CONSTRAINT {OWNER_FK} {FK_DEFINITION} NOT VALID')
        if not foreign_key or not foreign_key[1]:
            cursor.execute(f'ALTER TABLE {REVISIONS} VALIDATE CONSTRAINT {OWNER_FK}')


def uninstall(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='60s'")
        # The original single-column FKs remain installed throughout, including
        # ON DELETE SET NULL for progress and ON DELETE CASCADE for learners.
        foreign_key = _existing(cursor, REVISIONS, OWNER_FK, FK_DEFINITION)
        key = _owner_index(cursor)
        if foreign_key:
            cursor.execute(f'ALTER TABLE {REVISIONS} DROP CONSTRAINT {OWNER_FK}')
        if key:
            cursor.execute(f'DROP INDEX "Learner".{OWNER_KEY}')


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0036_legacy_hours_current_learner_identity')]
    operations = [migrations.RunPython(install, uninstall, hints={'learner_schema_migration': True})]
