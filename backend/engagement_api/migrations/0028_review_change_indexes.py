"""Bound the two watermark lookups. Never mark shared outbox rows processed."""
from django.db import migrations


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Default PostgreSQL database required')
    schema_editor.execute("""
        SET LOCAL lock_timeout='4s';
        SET LOCAL statement_timeout='20s';
        CREATE INDEX IF NOT EXISTS review_feedback_requested_at
          ON "Feedback".review_feedback_outbox(requested_at);
        CREATE INDEX IF NOT EXISTS review_delivery_assigned_at
          ON "Feedback".feedback_review_deliveries(assigned_at);
    """, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0027_graph_watches')]
    operations = [migrations.RunPython(install)]
