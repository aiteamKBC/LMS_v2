\set ON_ERROR_STOP on
BEGIN;
SET TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';

DO $guard$
BEGIN
  IF current_setting('neon.branch_id', true) IS DISTINCT FROM 'br-raspy-sky-abvs8lq9' THEN
    RAISE EXCEPTION 'Wrong Neon branch: expected br-raspy-sky-abvs8lq9';
  END IF;
  IF EXISTS (SELECT 1 FROM django_migrations
             WHERE app='learner_api' AND name='0030_monthly_actual_summary_events') THEN
    RAISE EXCEPTION '0030 is already recorded; do not run the adoption workflow';
  END IF;
END
$guard$;

WITH expected(event_id,schema_name,table_name) AS (VALUES
  (0,'Learner','learner_progress_entries'),(1,'Learner','learner_monthly_targets'),
  (2,'Learner','learners'),(3,'Learner','learning_reflection_submissions'),
  (4,'Learner','learner_activity_sources'),(5,'Learner','learner_activity_reporting_segments'),
  (6,'Learner','learner_journal_rows'),(7,'Learner','learner_activity_documents'),
  (8,'Learner','ksb_learner_progress'),(10,'Learner','learner_progress_historical_components'),
  (11,'Learner','subject_activity_attempts'),(12,'Learner','progress_transfer_requests'),
  (13,'Learner','progress_transfer_items'),(14,'Learner','learner_monthly_signatures'),
  (16,'Learner','manual_month_finalization_events'),(17,'Learner','source_lms_attendance'),
  (18,'curriculum','live_session_learner_attendance'),(19,'curriculum','live_session_occurrences'),
  (20,'curriculum','live_sessions'),(21,'curriculum','modules'),(22,'curriculum','components'),
  (23,'curriculum','source_activities'),(24,'curriculum','source_courses'),
  (25,'curriculum','historical_components'),(26,'curriculum','free_courses'),
  (27,'curriculum','free_course_weeks'),(28,'curriculum','free_programme_components')
), actual AS (
  SELECT substring(t.tgname from '^monthly_actual_event_([0-9]+)_')::integer event_id,
         n.nspname schema_name,c.relname table_name,count(*) trigger_count,
         bool_and(t.tgenabled='O') all_enabled
  FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
  JOIN pg_namespace n ON n.oid=c.relnamespace
  WHERE NOT t.tgisinternal
    AND t.tgname ~ '^monthly_actual_event_[0-9]+_(insert|update|delete)$'
  GROUP BY 1,2,3
)
SELECT e.*,a.trigger_count,a.all_enabled
FROM expected e LEFT JOIN actual a USING(event_id,schema_name,table_name)
ORDER BY e.event_id;

SELECT count(*) AS enabled_monthly_actual_triggers
FROM pg_trigger
WHERE NOT tgisinternal AND tgenabled='O'
  AND tgname ~ '^monthly_actual_event_[0-9]+_(insert|update|delete)$';

SELECT pg_get_functiondef(to_regprocedure('"Learner".monthly_actual_event_8()')) AS event_8,
       to_regprocedure('"Learner".monthly_actual_event_9()') AS obsolete_event_9,
       to_regprocedure('"Learner".monthly_actual_event_15()') AS removed_event_15,
       pg_get_functiondef(to_regprocedure('"Learner".invalidate_monthly_actuals(bigint[])')) AS invalidator;

SELECT app,name,applied FROM django_migrations
WHERE app='learner_api' AND name IN (
  '0029_monthly_actual_summary_storage','0030_monthly_actual_summary_events',
  '0041_la06b_model_state','0042_canonical_monthly_actual_invalidation')
ORDER BY name;

ROLLBACK;

