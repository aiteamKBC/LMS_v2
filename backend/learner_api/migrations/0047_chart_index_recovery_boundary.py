"""Verify the chart indexes and prohibit destructive automatic reversal.

0046 may adopt indexes created before its migration history entry. Its original
reverse function cannot distinguish those indexes from ones it created. Keep
that historical migration immutable, and require forward repair or a verified
restore instead of reversing through it. This is a single-parent verification
migration, not another merge. No learner data or schema objects are modified.
"""
import importlib

from django.db import migrations


INDEXES = (
    ('Learner', 'learner_progress_entries', 'chart_owner_component_ref_idx', 'component_ref', 'learner_id'),
    ('Learner', 'learner_progress_entries', 'chart_owner_curriculum_component_ref_idx', 'curriculum_component_ref', 'learner_id'),
    ('curriculum', 'live_session_learner_attendance', 'chart_owner_attendance_module_idx', 'module_catalogue_id', 'learner_profile_id'),
)


def verify(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Chart index recovery boundary requires PostgreSQL.')
    with schema_editor.connection.cursor() as cursor:
        for schema, table, name, key, included in INDEXES:
            cursor.execute('''SELECT t.relname, am.amname, i.indisvalid, i.indisready,
                       i.indisunique, i.indnkeyatts, i.indnatts,
                       pg_get_indexdef(i.indexrelid, 1, true),
                       pg_get_indexdef(i.indexrelid, 2, true),
                       pg_get_expr(i.indpred, i.indrelid)
                FROM pg_index i JOIN pg_class idx ON idx.oid=i.indexrelid
                JOIN pg_class t ON t.oid=i.indrelid
                JOIN pg_namespace n ON n.oid=idx.relnamespace
                JOIN pg_am am ON am.oid=idx.relam
                WHERE n.nspname=%s AND idx.relname=%s''', [schema, name])
            expected = (table, 'btree', True, True, False, 1, 2, key, included,
                        f'({key} IS NOT NULL)')
            if cursor.fetchone() != expected:
                raise RuntimeError(f'Unexpected or missing chart index: {schema}.{name}. '
                                   'Stop and review; do not drop or replace an existing index.')
        fix = importlib.import_module('learner_api.migrations.0046_component_chart_owner_lookup')
        cursor.execute('''SELECT p.prosrc FROM pg_proc p
            JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname='Coach' AND p.proname=%s AND p.pronargs=0''',
            [f'{fix.chart.PREFIX}{fix.COMPONENT_EVENT}'])
        row = cursor.fetchone()
        if row is None or ' '.join(fix.OWNERS.split()) not in ' '.join(row[0].split()):
            raise RuntimeError('Chart component function does not match the indexed owner lookup.')


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0046_component_chart_owner_lookup')]
    # Intentionally no reverse_code: Django must stop before 0046 can drop
    # adopted indexes. A no-op reverse would silently remove that protection.
    operations = [migrations.RunPython(verify, hints={'learner_schema_migration': True})]
