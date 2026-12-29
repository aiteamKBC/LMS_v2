"""Keep unknown original Free quiz start dates unknown during verified recovery."""
from django.db import migrations


SQL = r'''
ALTER TABLE "Learner".subject_activity_attempts
  DROP CONSTRAINT IF EXISTS subject_attempt_original_start_required;
ALTER TABLE "Learner".subject_activity_attempts ALTER COLUMN started_at DROP NOT NULL;
ALTER TABLE "Learner".subject_activity_attempts
  ADD CONSTRAINT subject_attempt_original_start_required CHECK (
    started_at IS NOT NULL OR coalesce((
      free_component_ref IS NOT NULL AND historical_component_ref IS NULL
      AND source_activity_fk IS NULL AND enrolment_id IS NULL AND aptem_id IS NULL
      AND group_id IS NULL AND activity_id IS NULL AND monthly_target_id IS NULL
      AND kind='quiz' AND passed IS NOT NULL AND completed=passed
      AND score_percent BETWEEN 0 AND 100
      AND definition->>'source_system'='old_lms'
      AND definition->'historical_import'='true'::jsonb
      AND definition->'historical_attempt_finalized'='true'::jsonb
      AND source_activity_snapshot->>'origin'='production_old_lms_quiz_history'
      AND jsonb_typeof(source_activity_snapshot->'original_attempt')='object'
      AND source_activity_snapshot #>> '{original_attempt,status}'=
          CASE WHEN passed THEN 'passed' ELSE 'failed' END
      AND (
        source_activity_snapshot #>> '{original_attempt,attempt_id}' ~ '^[0-9]+$'
        OR (
          passed IS TRUE
          AND source_activity_snapshot #>> '{original_attempt,attempt_id}' IS NULL
          AND source_activity_snapshot #>> '{original_result_identity,source_format}'='old_lms_raw_page'
          AND source_activity_snapshot #>> '{original_result_identity,source_account_id}' ~ '^[1-9][0-9]*$'
          AND source_activity_snapshot #>> '{original_result_identity,course_id}' ~ '^[1-9][0-9]*$'
          AND source_activity_snapshot #>> '{original_result_identity,quiz_id}' ~ '^[1-9][0-9]*$'
          AND source_activity_snapshot #>> '{original_result_identity,course_id}'=
              source_activity_snapshot->>'original_group_id'
          AND source_activity_snapshot #>> '{original_result_identity,quiz_id}'=
              source_activity_snapshot->>'original_activity_id'
          AND source_activity_snapshot #>> '{original_result,quiz_result,attempt_number}' ~ '^[1-9][0-9]*$'
          AND source_activity_snapshot #>> '{original_attempt,attempt_number}'=
              source_activity_snapshot #>> '{original_result,quiz_result,attempt_number}'
          AND source_activity_snapshot #> '{original_result,quiz_result,attempted}'='true'::jsonb
          AND source_activity_snapshot #> '{original_result,quiz_result,passed}'='true'::jsonb
          AND jsonb_typeof(source_activity_snapshot->'original_answers')='array'
          AND source_activity_snapshot->'original_answers'=
              source_activity_snapshot #> '{original_result,quiz_result,answers}'
          AND CASE WHEN
              source_activity_snapshot #>> '{original_result,quiz_result,score}' ~ '^[0-9]+([.][0-9]+)?$'
              AND source_activity_snapshot #>> '{original_result,quiz_result,maximum_score}' ~ '^[0-9]+([.][0-9]+)?$'
            THEN (source_activity_snapshot #>> '{original_result,quiz_result,maximum_score}')::numeric > 0
              AND score_percent * (source_activity_snapshot #>> '{original_result,quiz_result,maximum_score}')::numeric
                  = 100 * (source_activity_snapshot #>> '{original_result,quiz_result,score}')::numeric
            ELSE false END
        )
      )
    ),false));
'''


def forward(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Verified historical quiz dates require PostgreSQL.')
    schema_editor.execute("SET LOCAL lock_timeout='5s'")
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0051_exact_imported_extra_durations')]
    operations = [migrations.RunPython(forward, hints={'learner_schema_migration': True})]
