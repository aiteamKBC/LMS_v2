\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SELECT pg_advisory_xact_lock(12062026, 30);

DO $guard$
DECLARE
  source_count integer;
  trigger_count integer;
BEGIN
  IF current_setting('neon.branch_id', true) IS DISTINCT FROM 'br-raspy-sky-abvs8lq9' THEN
    RAISE EXCEPTION 'Wrong Neon branch: expected br-raspy-sky-abvs8lq9';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM django_migrations
                 WHERE app='learner_api' AND name='0029_monthly_actual_summary_storage') THEN
    RAISE EXCEPTION 'Refuse inconsistent history: reconcile 0029 storage first';
  END IF;
  IF EXISTS (SELECT 1 FROM django_migrations
             WHERE app='learner_api' AND name='0030_monthly_actual_summary_events') THEN
    RAISE EXCEPTION '0030 is already recorded';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_attribute
                 WHERE attrelid=to_regclass('"Learner".learner_monthly_targets')
                   AND attname='actual_summary' AND NOT attisdropped
                   AND format_type(atttypid,atttypmod)='jsonb') THEN
    RAISE EXCEPTION '0030 storage prerequisite is not physically present';
  END IF;
  SELECT count(DISTINCT substring(tgname from '^monthly_actual_event_([0-9]+)_')::integer),
         count(*) FILTER (WHERE tgenabled='O')
    INTO source_count,trigger_count
  FROM pg_trigger WHERE NOT tgisinternal
    AND tgname ~ '^monthly_actual_event_[0-9]+_(insert|update|delete)$';
  IF source_count<>27 OR trigger_count<>81 THEN
    RAISE EXCEPTION 'Unexpected installed baseline: % sources / % enabled triggers',source_count,trigger_count;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_trigger WHERE NOT tgisinternal
             AND tgname ~ '^monthly_actual_event_(9|15)_(insert|update|delete)$') THEN
    RAISE EXCEPTION 'Removed Event 9/15 trigger is still active';
  END IF;
  IF to_regprocedure('"Learner".monthly_actual_event_8()') IS NULL
     OR to_regprocedure('"Learner".invalidate_monthly_actuals(bigint[])') IS NULL THEN
    RAISE EXCEPTION 'Installed monthly invalidation functions are incomplete';
  END IF;
END
$guard$;

INSERT INTO django_migrations(app,name,applied)
VALUES ('learner_api','0030_monthly_actual_summary_events',CURRENT_TIMESTAMP);

SELECT app,name,applied FROM django_migrations
WHERE app='learner_api' AND name='0030_monthly_actual_summary_events';

-- OWNER REVIEW DEFAULT: this file performs no durable write as committed.
-- Replace only this final ROLLBACK with COMMIT after individual reconciliation
-- evidence and maintenance-window approval.
ROLLBACK;

