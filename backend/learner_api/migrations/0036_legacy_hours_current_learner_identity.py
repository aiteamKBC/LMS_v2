"""Use current learner IDs for historical-hours ownership, without replaying hours.

Requires the separately reviewed current-profile links from 0035. Unmatched
archive rows retain a NULL current learner and their original legacy primary key.
No data import, monthly recalculation, polling, or application startup hooks.
"""
import importlib
import re

from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


base = importlib.import_module('learner_api.migrations.0033_source_lms_actual_hours_links')
profile = importlib.import_module('learner_api.migrations.0035_source_lms_actual_hours_profile')
OLD, SOURCES, LEARNERS = base.OLD, base.SOURCES, base.LEARNERS
OWNER_FK = 'source_actual_learner_fk'
ROW_FK = 'activity_source_legacy_actual_row_fk'
ROW_KEY = 'source_actual_legacy_owner_uniq'
COMPLETE_KEY = 'activity_source_legacy_actual_complete_key'
OWNER_DEFINITION = f'FOREIGN KEY (learner_id) REFERENCES {LEARNERS} (id) ON UPDATE RESTRICT ON DELETE RESTRICT'
ROW_DEFINITION = (f'FOREIGN KEY (legacy_actual_learner_id, legacy_actual_kind, legacy_actual_ref, learner_id) '
                  f'REFERENCES {OLD} (legacy_learner_id, kind, ref, learner_id) '
                  'ON UPDATE RESTRICT ON DELETE RESTRICT')
KEY_DEFINITION = 'UNIQUE (legacy_learner_id, kind, ref, learner_id)'
COMPLETE_DEFINITION = 'CHECK (num_nonnulls(legacy_actual_learner_id, legacy_actual_kind, legacy_actual_ref) IN (0, 3))'
INDEXES = {
    'source_actual_learner_idx': (OLD, '(learner_id) WHERE (learner_id IS NOT NULL)'),
    'source_actual_learner_month_idx': (OLD, '(learner_id, month)'),
    'source_actual_learner_activity_idx': (OLD, "(learner_id, activity_date, start_time) WHERE (reporting_method = 'System'::text)"),
    base.INDEX: (SOURCES, '(legacy_actual_learner_id, legacy_actual_kind, legacy_actual_ref, learner_id) '
                         'WHERE (legacy_actual_learner_id IS NOT NULL)'),
}


def _require_constraint(cursor, table, name, expected):
    existing = base._constraint(cursor, table, name)
    if not existing or not existing[1] or base._normalise(existing[0]) != base._normalise(expected):
        raise RuntimeError(f'Expected validated constraint {name}; preserve the existing schema.')


def _indexes(cursor):
    for name, (table, suffix) in INDEXES.items():
        definition = f'CREATE INDEX {name} ON {table} USING btree {suffix}'
        cursor.execute('''SELECT pg_get_indexdef(indexrelid),indisvalid FROM pg_index
            WHERE indexrelid=to_regclass(%s)''', [f'"Learner".{name}'])
        existing = cursor.fetchone()
        if not existing:
            cursor.execute(definition)
        elif not existing[1] or base._normalise(existing[0]) != base._normalise(definition):
            raise RuntimeError(f'Unexpected index {name}; no index was replaced.')


def _verify_current(cursor):
    columns = base._columns(cursor, OLD)
    source_columns = base._columns(cursor, SOURCES)
    if (columns.get('learner_id') != ('bigint', False, None, '', '')
            or columns.get('legacy_learner_id', ())[:2] != ('bigint', True)
            or any(key in columns for key in ('aptem_id', 'learner_profile_id'))
            or 'legacy_actual_aptem_id' in source_columns):
        raise RuntimeError('Unexpected current-learner schema.')
    _require_constraint(cursor, OLD, OWNER_FK, OWNER_DEFINITION)
    _require_constraint(cursor, OLD, ROW_KEY, KEY_DEFINITION)
    _require_constraint(cursor, SOURCES, ROW_FK, ROW_DEFINITION)
    complete = base._constraint(cursor, SOURCES, COMPLETE_KEY)
    # PostgreSQL renders IN as = ANY (ARRAY[...]). Check its semantics explicitly.
    expected = 'CHECK (num_nonnulls(legacy_actual_learner_id, legacy_actual_kind, legacy_actual_ref) = ANY (ARRAY[0, 3]))'
    normalise = lambda value: re.sub(r'[\s()]', '', value)
    if not complete or not complete[1] or normalise(complete[0]) != normalise(expected):
        raise RuntimeError('Legacy references must be entirely present or entirely absent.')
    _indexes(cursor)


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='120s'")
        cursor.execute('SELECT to_regclass(%s),to_regclass(%s)', [OLD, SOURCES])
        present = cursor.fetchone()
        if not any(present):
            return
        if not all(present):
            raise RuntimeError('Both historical hours and activity sources are required.')
        # Removing owner FKs also locks their referenced learners table. Take
        # the parent lock first to avoid a cycle with ongoing learner writes.
        cursor.execute(f'LOCK TABLE {LEARNERS}, {OLD}, {SOURCES} IN ACCESS EXCLUSIVE MODE')
        columns = base._columns(cursor, OLD)
        if 'legacy_learner_id' in columns:
            _verify_current(cursor)
            return
        if (columns.get('learner_id', ())[:2] != ('bigint', True)
                or columns.get('learner_profile_id') != ('bigint', False, None, '', '')
                or columns.get('aptem_id', ())[:2] != ('bigint', False)):
            raise RuntimeError('Reviewed current-profile links must exist before changing identity.')
        _require_constraint(cursor, SOURCES, base.ROW_FK, base.ROW_DEFINITION)
        _require_constraint(cursor, SOURCES, base.OWNER_FK, base.OWNER_DEFINITION)
        _require_constraint(cursor, OLD, base.OLD_KEY, base.OLD_DEFINITION)
        _require_constraint(cursor, OLD, profile.FK, profile.DEFINITION)
        cursor.execute(f'''SELECT 1 FROM {SOURCES} s JOIN {OLD} h
            ON (h.learner_id,h.kind,h.ref,h.aptem_id)=
               (s.legacy_actual_learner_id,s.legacy_actual_kind,s.legacy_actual_ref,s.legacy_actual_aptem_id)
            WHERE h.learner_profile_id IS DISTINCT FROM s.learner_id LIMIT 1''')
        if cursor.fetchone():
            raise RuntimeError('Resolve the existing source/profile mismatch before removing Aptem.')
        # PL/pgSQL can hide column references from pg_depend; do not silently drop
        # an identity used by a newly introduced trigger or stored routine.
        cursor.execute('''SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname NOT IN ('pg_catalog','information_schema')
              AND (strpos(lower(p.prosrc),'source_lms_actual_hours')>0
                   OR strpos(lower(p.prosrc),'legacy_actual_aptem_id')>0) LIMIT 1''')
        if cursor.fetchone():
            raise RuntimeError('Review stored routines before changing historical identity.')
        cursor.execute('''SELECT 1 FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
            WHERE NOT t.tgisinternal AND t.tgrelid=ANY(%s::regclass[])
              AND (strpos(lower(p.prosrc),'aptem_id')>0
                   OR strpos(lower(p.prosrc),'learner_profile_id')>0
                   OR t.tgrelid=to_regclass(%s)) LIMIT 1''', [[OLD, SOURCES], OLD])
        if cursor.fetchone():
            raise RuntimeError('Review identity-dependent triggers before changing the schema.')
        cursor.execute(f'ALTER TABLE {SOURCES} DROP CONSTRAINT {base.ROW_FK}, DROP CONSTRAINT {base.OWNER_FK}')
        cursor.execute(f'ALTER TABLE {OLD} DROP CONSTRAINT {profile.FK}, DROP CONSTRAINT {profile.CHECK}, '
                       f'DROP CONSTRAINT {base.OLD_KEY}')
        cursor.execute(f'ALTER TABLE {OLD} RENAME COLUMN learner_id TO legacy_learner_id')
        cursor.execute(f'ALTER TABLE {OLD} RENAME COLUMN learner_profile_id TO learner_id')
        cursor.execute(f'ALTER INDEX "Learner".{profile.INDEX} RENAME TO source_actual_learner_idx')
        # RESTRICT is intentional: unknown dependent views/constraints abort the
        # transaction instead of being discarded with CASCADE.
        cursor.execute(f'ALTER TABLE {SOURCES} DROP COLUMN legacy_actual_aptem_id RESTRICT')
        cursor.execute(f'ALTER TABLE {OLD} DROP COLUMN aptem_id RESTRICT')
        base._ensure_constraint(cursor, OLD, OWNER_FK, OWNER_DEFINITION, foreign=True)
        base._ensure_constraint(cursor, OLD, ROW_KEY, KEY_DEFINITION)
        cursor.execute(f'ALTER TABLE {SOURCES} ADD CONSTRAINT {COMPLETE_KEY} {COMPLETE_DEFINITION}')
        base._ensure_constraint(cursor, SOURCES, ROW_FK, ROW_DEFINITION, foreign=True)
        _verify_current(cursor)


def uninstall(apps, schema_editor):
    raise IrreversibleError('Restore removed external IDs only from the verified pre-migration backup.')


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0035_source_lms_actual_hours_profile')]
    operations = [migrations.RunPython(install, uninstall, hints={'learner_schema_migration': True})]
