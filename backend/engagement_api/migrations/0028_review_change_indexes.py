"""Bound the two watermark lookups. Never mark shared outbox rows processed."""
from django.db import migrations


def _ensure_index(schema_editor, table, column, name):
    # The shared outbox may have a different owner. Even CREATE INDEX IF NOT
    # EXISTS checks table ownership before noticing a pre-provisioned index.
    quote = schema_editor.quote_name
    relation = f'"Feedback".{quote(table)}'
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("""
            SELECT i.indrelid = %s::regclass AND i.indisvalid AND i.indisready
                   AND i.indpred IS NULL AND i.indnkeyatts = 1
                   AND a.attname = %s AND am.amname = 'btree' AND op.opcdefault
            FROM pg_catalog.pg_class c
            LEFT JOIN pg_catalog.pg_index i ON i.indexrelid = c.oid
            LEFT JOIN pg_catalog.pg_attribute a
                ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]
            LEFT JOIN pg_catalog.pg_am am ON am.oid = c.relam
            LEFT JOIN pg_catalog.pg_opclass op ON op.oid = i.indclass[0]
            WHERE c.oid = to_regclass(%s)
        """, [relation, column, f'"Feedback".{quote(name)}'])
        existing = cursor.fetchone()
    if existing is None:
        schema_editor.execute(f'CREATE INDEX {quote(name)} ON {relation} ({quote(column)})')
    elif not existing[0]:
        raise RuntimeError(f'Incompatible Feedback index: {name}. Verify it with the table owner.')


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Default PostgreSQL database required')
    schema_editor.execute("""
        SET LOCAL lock_timeout='4s';
        SET LOCAL statement_timeout='20s';
    """, params=None)
    _ensure_index(schema_editor, 'review_feedback_outbox', 'requested_at', 'review_feedback_requested_at')
    _ensure_index(schema_editor, 'feedback_review_deliveries', 'assigned_at', 'review_delivery_assigned_at')


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0027_graph_watches')]
    operations = [migrations.RunPython(install)]
