-- ST-07B provisioning PROPOSAL ONLY. Not a migration; not executed.
-- Verified against lms-ideal-architecture / neondb on 2026-12-08.
-- DB-team review and explicit deployment authorisation are required.
-- Existing installations: compare catalogues with reading_workspaces.contract.json
-- and adopt the existing table in deployment bookkeeping. Do not fake a Django
-- migration, create a second table, rebuild the table, or rewrite existing rows.
-- Fresh environments only: the Learner schema and login."Login_accounts" must
-- already exist. Run as the DB-team-approved owner; grants are a separate review.
BEGIN;
DO $$ BEGIN
  IF to_regclass('"Learner".reading_workspaces') IS NOT NULL THEN
    RAISE EXCEPTION 'Existing reading_workspaces must be verified and adopted; no DDL performed';
  END IF;
END $$;
CREATE TABLE "Learner".reading_workspaces (
    account_id bigint NOT NULL REFERENCES login."Login_accounts"(id) ON DELETE CASCADE,
    component_ref varchar(100) NOT NULL,
    document_version varchar(64) NOT NULL CHECK (document_version ~ '^[a-f0-9]{64}$'),
    preferences jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(preferences) = 'object'),
    notes jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(notes) = 'array'),
    revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, component_ref, document_version)
);
COMMIT;
