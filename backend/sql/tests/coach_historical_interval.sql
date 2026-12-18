-- Run with psql -X -f on a newly created, disposable local database only.
\set ON_ERROR_STOP on
BEGIN;
DO $guard$
BEGIN
    IF current_database() <> 'lms_gate_interval' OR current_user <> 'localgate'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet OR to_regnamespace('Coach') IS NOT NULL THEN
        RAISE EXCEPTION 'Only an empty local interval test cluster is supported';
    END IF;
END;
$guard$;
CREATE SCHEMA "Coach";
CREATE TABLE "Coach".coaching_recording_job (
    key text PRIMARY KEY, owner_email text, kind text, state text, context jsonb, result jsonb,
    claim uuid, lease_until timestamptz, last_success_at timestamptz, next_run_at timestamptz,
    updated_at timestamptz, attempts int, error_code text
);

\ir ../2026-12-18_coach_historical_interval.sql
DO $$
DECLARE
    tick timestamptz := '2026-10-27T10:00:00Z';
    observed interval;
    example record;
BEGIN
    FOR example IN SELECT * FROM (VALUES
        ('attendance', '2026-10-25T10:00:00Z', 300, 14400),
        ('attendance', '2026-10-25T11:00:00+01:00', 3600, 14400),
        ('attendance', '2026-10-25T10:00:01Z', 300, 300),
        ('attendance', '2026-09-01T10:00:00+00:00', 3600, 14400),
        ('attendance', '2026-09-01T10:00:00+00:00', 30, 30),
        ('attendance', '2026-09-01T10:00:00Z', 86400, 86400),
        ('attendance', '2026-09-01T10:00:00', 300, 300),
        ('attendance', '2026-99-01T10:00:00Z', 300, 300),
        ('evidence', '2026-10-23T10:00:00.123456Z', 3600, 14400),
        ('evidence', '2026-10-20T10:00:00Z', 86400, 86400),
        ('evidence', '2026-10-27T09:00:00Z', 3600, 3600),
        ('calendar', '2026-09-01T10:00:00Z', 300, 300),
        ('review-link', '2026-09-01T10:00:00Z', 300, 300)
    ) AS cases(kind, ends, delay, expected)
    LOOP
        INSERT INTO "Coach".coaching_recording_job
            (key, owner_email, kind, state, context, claim, lease_until)
        VALUES ('test', 'example.invalid', example.kind, 'running', jsonb_build_object('end', example.ends),
                gen_random_uuid(), tick + interval '1 minute');
        UPDATE "Coach".coaching_recording_job SET state='idle', last_success_at=tick, updated_at=tick,
            result='{"reportCount":0,"artifacts":[]}', claim=NULL, lease_until=NULL, attempts=0, error_code='',
            next_run_at=tick+make_interval(secs=>example.delay)
            WHERE key='test' RETURNING next_run_at-last_success_at INTO observed;
        IF observed IS DISTINCT FROM make_interval(secs=>example.expected) THEN
            RAISE EXCEPTION 'Unexpected delay in case %', example;
        END IF;
        UPDATE "Coach".coaching_recording_job SET state='queued', next_run_at=tick WHERE key='test'
            RETURNING next_run_at-last_success_at INTO observed;
        IF observed IS DISTINCT FROM interval '0' THEN
            RAISE EXCEPTION 'Manual retry was delayed';
        END IF;
        DELETE FROM "Coach".coaching_recording_job WHERE key='test';
    END LOOP;
END;
$$;
ROLLBACK;
