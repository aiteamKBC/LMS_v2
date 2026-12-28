"""Preserve exact Production durations without expanding native input limits."""
from django.db import migrations


SOURCE_MATCH = r"""coalesce((source_reflection_id IS NOT NULL
    AND reflection_payload->>'id'=source_reflection_id::text
    AND CASE WHEN reflection_payload->>'actual_time_hours' ~ '^[+]?[0-9]+([.][0-9]+)?$'
        THEN requested_minutes=(reflection_payload->>'actual_time_hours')::numeric*60
             AND requested_minutes>0
        ELSE FALSE END),false)"""


def forward(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Exact imported Extra Activity durations require PostgreSQL.')
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute('LOCK TABLE "Learner".extra_activities IN ACCESS EXCLUSIVE MODE')
        cursor.execute('''SELECT pg_get_expr(conbin,conrelid)
            FROM pg_constraint WHERE conrelid='"Learner".extra_activities'::regclass
              AND conname='extra_activities_requested_minutes_check' AND contype='c' ''')
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError('Existing Extra Activity duration constraint is required.')
        original = row[0]
        cursor.execute('''ALTER TABLE "Learner".extra_activities
            ALTER COLUMN requested_minutes TYPE numeric USING requested_minutes::numeric,
            ALTER COLUMN approved_minutes TYPE numeric USING approved_minutes::numeric''')
        cursor.execute('''SELECT 1 FROM pg_constraint
            WHERE conrelid='"Learner".extra_activities'::regclass
              AND conname='extra_activities_exact_duration_check' ''')
        if cursor.fetchone() is None:
            cursor.execute('ALTER TABLE "Learner".extra_activities DROP CONSTRAINT extra_activities_requested_minutes_check')
            # Preserve the complete existing rule, including its previously
            # reviewed historical exceptions. Only a matching original receipt
            # can add a new exception; learner/API writes cannot supply it.
            cursor.execute('ALTER TABLE "Learner".extra_activities ADD CONSTRAINT extra_activities_requested_minutes_check CHECK (('
                           + original + ') OR ' + SOURCE_MATCH + ')')
            cursor.execute('ALTER TABLE "Learner".extra_activities ADD CONSTRAINT extra_activities_exact_duration_check CHECK ('
                           + '(requested_minutes=trunc(requested_minutes) OR ' + SOURCE_MATCH + ') AND '
                           + '(approved_minutes IS NULL OR approved_minutes=trunc(approved_minutes) OR ('
                           + SOURCE_MATCH + ' AND approved_minutes=requested_minutes)))')


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0050_plan_component_retirement')]
    operations = [migrations.RunPython(forward, hints={'learner_schema_migration': True})]
