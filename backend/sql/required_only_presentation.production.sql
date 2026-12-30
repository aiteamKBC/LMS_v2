-- FOR APPROVAL ONLY. Not applied to Production by the acceptance task.
-- Exact target: neondb / br-lucky-resonance-abhjt0li.
-- Execute as one transaction, with stop-on-error (psql -X -v ON_ERROR_STOP=1 -f ...).
-- Creates only this feature's empty table and records only migration 0031.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

DO $required_only_target$
BEGIN
    IF current_database() <> 'neondb'
       OR current_setting('neon.branch_id', true) IS DISTINCT FROM 'br-lucky-resonance-abhjt0li' THEN
        RAISE EXCEPTION 'Required Only: wrong Production database/branch';
    END IF;
    IF to_regclass('public.django_migrations') IS NULL THEN
        RAISE EXCEPTION 'Required Only: canonical migration history is missing';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_event_trigger WHERE evtenabled <> 'D') THEN
        RAISE EXCEPTION 'Required Only: review enabled DDL event triggers before applying';
    END IF;
END
$required_only_target$;

LOCK TABLE public.django_migrations IN SHARE ROW EXCLUSIVE MODE;

DO $required_only_history$
BEGIN
    IF (SELECT count(*) FROM public.django_migrations
        WHERE app = 'learner_api' AND name = '0030_studio_reading_workspaces') <> 1 THEN
        RAISE EXCEPTION 'Required Only: dependency 0030 must already be recorded exactly once';
    END IF;
    IF EXISTS (SELECT 1 FROM public.django_migrations
        WHERE app = 'learner_api' AND name = '0031_learner_presentation_settings')
       OR to_regclass('"Learner".presentation_settings') IS NOT NULL THEN
        RAISE EXCEPTION 'Required Only: table/history already exists; inspect, do not overwrite or reapply';
    END IF;
END
$required_only_history$;

CREATE TABLE "Learner".presentation_settings (
    enrolment_id integer PRIMARY KEY REFERENCES enrolment."Created_users"(id) ON DELETE CASCADE,
    required_activities_only boolean NOT NULL DEFAULT false,
    updated_by bigint NOT NULL REFERENCES login."Login_accounts"(id),
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT INTO public.django_migrations (app, name, applied)
VALUES ('learner_api', '0031_learner_presentation_settings', CURRENT_TIMESTAMP);

COMMIT;
