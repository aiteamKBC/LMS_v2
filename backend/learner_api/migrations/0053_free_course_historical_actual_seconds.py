"""Preserve historical awards, including schemas repaired before this migration."""
from django.db import migrations, models


SQL = '''
ALTER TABLE "Learner".learner_free_course_progress
    ADD COLUMN IF NOT EXISTS historical_actual_seconds integer;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid='"Learner".learner_free_course_progress'::regclass
          AND attname='historical_actual_seconds' AND NOT attisdropped
          AND atttypid='integer'::regtype AND NOT attnotnull
          AND NOT atthasdef AND attgenerated=''
    ) THEN
        RAISE EXCEPTION 'Historical seconds must be a nullable integer without a default';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid='"Learner".learner_free_course_progress'::regclass
          AND conname='free_progress_historical_actual_seconds_nonnegative'
    ) THEN
        ALTER TABLE "Learner".learner_free_course_progress
            ADD CONSTRAINT free_progress_historical_actual_seconds_nonnegative
            CHECK (historical_actual_seconds >= 0);
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid='"Learner".learner_free_course_progress'::regclass
          AND conname='free_progress_historical_actual_seconds_nonnegative'
          AND contype='c' AND convalidated
          AND pg_get_expr(conbin,conrelid)='(historical_actual_seconds >= 0)'
    ) THEN
        RAISE EXCEPTION 'Historical seconds constraint differs from the reviewed nonnegative check';
    END IF;
END $$;
'''


def forward(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Historical Free Course seconds require PostgreSQL.')
    if schema_editor.connection.alias != 'default':
        raise RuntimeError('Historical Free Course seconds require the default database.')
    schema_editor.execute("SET LOCAL lock_timeout='5s'")
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0052_verified_historical_quiz_dates')]
    # Intentionally irreversible: dropping this column would destroy history.
    operations = [
        migrations.RunPython(
            forward, hints={'learner_schema_migration': True},
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name='learnerfreecourseprogress',
                    name='historical_actual_seconds',
                    field=models.IntegerField(null=True, blank=True),
                ),
                migrations.AddConstraint(
                    model_name='learnerfreecourseprogress',
                    constraint=models.CheckConstraint(
                        condition=models.Q(historical_actual_seconds__gte=0),
                        name='free_progress_historical_actual_seconds_nonnegative',
                    ),
                ),
            ],
        ),
    ]
