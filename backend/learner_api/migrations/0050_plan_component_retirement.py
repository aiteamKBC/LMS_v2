"""Retain historical assignment ownership independently of its parent module."""
from django.db import migrations, models


ADD_COLUMN = 'ALTER TABLE "Learner".learner_training_plan_components ADD COLUMN IF NOT EXISTS retired_at timestamptz NULL'


def forward(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Component retirement requires PostgreSQL.')
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute(ADD_COLUMN)
        cursor.execute('''SELECT a.atttypid='timestamptz'::regtype,
                   a.attnotnull,a.atthasdef,a.attgenerated
            FROM pg_attribute a
            WHERE a.attrelid='"Learner".learner_training_plan_components'::regclass
              AND a.attname='retired_at' AND NOT a.attisdropped''')
        if cursor.fetchone() != (True, False, False, ''):
            raise RuntimeError('Component retirement requires a nullable timestamptz without a default.')


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0049_merge_assignment_booking_exemptions')]
    operations = [
        migrations.RunPython(forward, hints={'learner_schema_migration': True}),
        migrations.SeparateDatabaseAndState(state_operations=[migrations.AddField(
            model_name='learnertrainingplancomponent', name='retired_at',
            field=models.DateTimeField(null=True, blank=True),
        )]),
    ]
