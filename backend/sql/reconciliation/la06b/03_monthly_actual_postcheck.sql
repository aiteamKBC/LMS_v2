\set ON_ERROR_STOP on
BEGIN;
SET TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';

DO $guard$
DECLARE trigger_count integer;
BEGIN
  IF current_setting('neon.branch_id', true) IS DISTINCT FROM 'br-raspy-sky-abvs8lq9' THEN
    RAISE EXCEPTION 'Wrong Neon branch: expected br-raspy-sky-abvs8lq9';
  END IF;
  SELECT count(*) INTO trigger_count FROM pg_trigger
  WHERE NOT tgisinternal AND tgenabled='O'
    AND tgname ~ '^monthly_actual_event_[0-9]+_(insert|update|delete)$';
  IF trigger_count<>81 THEN
    RAISE EXCEPTION 'Expected 81 enabled canonical triggers, found %',trigger_count;
  END IF;
  IF obj_description(to_regprocedure('"Learner".invalidate_monthly_actuals(bigint[])'),'pg_proc')
       IS DISTINCT FROM 'lms-monthly-actual-contract:la09c-v1:invalidator' THEN
    RAISE EXCEPTION 'Canonical invalidator marker is absent';
  END IF;
  IF to_regprocedure('"Learner".monthly_actual_event_9()') IS NOT NULL
     OR to_regprocedure('"Learner".monthly_actual_event_15()') IS NOT NULL THEN
    RAISE EXCEPTION 'Obsolete Event 9/15 function remains';
  END IF;
END
$guard$;

SELECT app,name,applied FROM django_migrations
WHERE app='learner_api' AND name IN (
  '0030_monthly_actual_summary_events','0041_la06b_model_state',
  '0042_canonical_monthly_actual_invalidation') ORDER BY name;

SELECT substring(p.proname from '^monthly_actual_event_([0-9]+)$')::integer AS event_id,
       obj_description(p.oid,'pg_proc') AS marker
FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
WHERE n.nspname='Learner' AND p.pronargs=0
  AND p.proname ~ '^monthly_actual_event_[0-9]+$'
ORDER BY event_id;

ROLLBACK;
