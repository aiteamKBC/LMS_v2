"""Give preserved old hours an optional current learner profile identity.

learner_id remains the original LMS key. learner_profile_id is learners.id;
APTem is an additional identity check, never the current profile primary key.
No history is imported, recalculated or populated by this schema migration.
"""
import importlib
import re

from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


base = importlib.import_module('learner_api.migrations.0033_source_lms_actual_hours_links')
TABLE = base.OLD
COLUMN = 'learner_profile_id'
FK = 'source_actual_profile_identity_fk'
CHECK = 'source_actual_linked_profile_has_aptem'
INDEX = 'source_actual_profile_idx'
DEFINITION = (f'FOREIGN KEY (learner_profile_id, aptem_id) REFERENCES {base.LEARNERS} '
              '(id, aptem_id) ON UPDATE RESTRICT ON DELETE RESTRICT')
INDEX_SQL = (f'CREATE INDEX {INDEX} ON {TABLE} USING btree (learner_profile_id) '
             'WHERE (learner_profile_id IS NOT NULL)')


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='60s'")
        cursor.execute('SELECT to_regclass(%s)', [TABLE])
        if cursor.fetchone()[0] is None:
            return
        columns = base._columns(cursor, TABLE)
        if columns.get('learner_id', ())[:2] != ('bigint', True) or columns.get('aptem_id', ())[:2] != ('bigint', False):
            raise RuntimeError('Unexpected legacy learner identity definition.')
        if COLUMN in columns and columns[COLUMN] != ('bigint', False, None, '', ''):
            raise RuntimeError('Unexpected current profile column; no field was replaced.')
        if COLUMN not in columns:
            cursor.execute(f'ALTER TABLE {TABLE} ADD COLUMN {COLUMN} bigint NULL')
        check_definition = 'CHECK (learner_profile_id IS NULL OR aptem_id IS NOT NULL)'
        check = base._constraint(cursor, TABLE, CHECK)
        # PostgreSQL adds redundant parentheses around both NULL predicates.
        if check and re.sub(r'[\s()]', '', check[0].removesuffix(' NOT VALID')) != re.sub(r'[\s()]', '', check_definition):
            raise RuntimeError('Unexpected current-profile identity check.')
        if not check:
            cursor.execute(f'ALTER TABLE {TABLE} ADD CONSTRAINT {CHECK} {check_definition}')
        elif not check[1]:
            cursor.execute(f'ALTER TABLE {TABLE} VALIDATE CONSTRAINT {CHECK}')
        base._ensure_constraint(cursor, TABLE, FK, DEFINITION, foreign=True)
        cursor.execute('''SELECT pg_get_indexdef(indexrelid),indisvalid FROM pg_index
            WHERE indexrelid=to_regclass(%s)''', [f'"Learner".{INDEX}'])
        index = cursor.fetchone()
        if index is None:
            cursor.execute(INDEX_SQL)
        elif not index[1] or base._normalise(index[0]) != base._normalise(INDEX_SQL):
            raise RuntimeError('Unexpected current-profile index.')


def uninstall(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        if COLUMN not in base._columns(cursor, TABLE):
            return
        cursor.execute(f'LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE')
        cursor.execute(f'SELECT 1 FROM {TABLE} WHERE {COLUMN} IS NOT NULL LIMIT 1')
        if cursor.fetchone():
            raise IrreversibleError('Current learner links are populated; preserve them.')
        cursor.execute(f'ALTER TABLE {TABLE} DROP CONSTRAINT {FK}, DROP CONSTRAINT {CHECK}')
        cursor.execute(f'DROP INDEX "Learner".{INDEX}')
        cursor.execute(f'ALTER TABLE {TABLE} DROP COLUMN {COLUMN}')


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0034_assignment_monthly_target_link')]
    operations = [migrations.RunPython(install, uninstall, hints={'learner_schema_migration': True})]
