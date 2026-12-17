"""Retire current assignment without deleting its historical ownership tree."""
import importlib
from django.db import migrations, models


ADD_COLUMN = 'ALTER TABLE "Learner".learner_training_plan_modules ADD COLUMN IF NOT EXISTS retired_at timestamptz NULL'


def forward(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Assignment retirement migration requires PostgreSQL.')
    events = importlib.import_module('coach_api.migrations.0042_activity_plan_database_events')
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='90s'")
        cursor.execute(ADD_COLUMN)
        cursor.execute('''SELECT a.atttypid='timestamptz'::regtype,
                   a.attnotnull, a.atthasdef, a.attgenerated
            FROM pg_attribute a
            WHERE a.attrelid='"Learner".learner_training_plan_modules'::regclass
              AND a.attname='retired_at' AND NOT a.attisdropped''')
        if cursor.fetchone() != (True, False, False, ''):
            raise RuntimeError('Assignment retirement requires a nullable timestamptz without a default or generated expression.')
        # Existing transition triggers must see a retirement/reactivation even
        # when the owner, module and order remain unchanged.
        for index, (schema, table, owners, fields) in enumerate(events.SPECS):
            if (schema, table) == ('Learner', 'learner_training_plan_modules'):
                cursor.execute('''SELECT tgname FROM pg_trigger
                    WHERE tgrelid='"Learner".learner_training_plan_modules'::regclass
                      AND tgfoid=to_regprocedure(%s) AND tgenabled='O'
                      AND NOT tgisinternal''', [f'"Learner".{events.PREFIX}{index}()'])
                expected = {f'{events.PREFIX}{index}_{op}' for op in ('insert', 'update', 'delete')}
                if {row[0] for row in cursor.fetchall()} != expected:
                    raise RuntimeError('Assignment retirement requires the enabled canonical activity triggers from coach migration 0042.')
                cursor.execute(events.definition(index, owners, [*fields, 'retired_at']))


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0047_chart_index_recovery_boundary'),
                    ('coach_api', '0042_activity_plan_database_events')]
    # Keep the irreversible operation visible to Django's reverse preflight.
    # SeparateDatabaseAndState itself reports reversible even when a nested
    # RunPython has no reverse function.
    operations = [
        migrations.RunPython(forward, hints={'learner_schema_migration': True}),
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.AddField(
                model_name='learnertrainingplanmodule', name='retired_at',
                field=models.DateTimeField(null=True, blank=True),
            )],
        ),
    ]
