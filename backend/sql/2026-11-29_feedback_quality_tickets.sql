-- TARGET: canonical LMS default database (DATABASE_URL), containing "Feedback".
-- NOT the separate Database_ticket_system database.
-- Standalone copy of engagement_api/migrations/0016_feedback_quality_tickets.py.
-- This installs its backing table without marking a Django migration applied.
-- The canonical migration can subsequently run its idempotent installation.
BEGIN;
        SET LOCAL lock_timeout = '5s';
        SET LOCAL statement_timeout = '30s';
        DO $$ BEGIN
            IF to_regclass('"Feedback".quality_tickets') IS NOT NULL
               AND obj_description(to_regclass('"Feedback".quality_tickets'),'pg_class')
                   IS DISTINCT FROM 'LMS feedback Quality ticket automation v1' THEN
                RAISE EXCEPTION 'An unrecognized Feedback quality_tickets table already exists';
            END IF;
        END; $$;
        CREATE TABLE IF NOT EXISTS "Feedback".quality_tickets (
            response_id bigint PRIMARY KEY REFERENCES "Feedback".feedback_responses(id) ON DELETE RESTRICT,
            ticket_id uuid NOT NULL UNIQUE,
            state varchar(20) NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','synced','failed','not_required')),
            attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            error text NOT NULL DEFAULT '',
            ticket_data jsonb NOT NULL DEFAULT '{}'::jsonb,
            requested_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            next_attempt_at timestamptz NOT NULL DEFAULT now()
        );
        COMMENT ON TABLE "Feedback".quality_tickets IS 'LMS feedback Quality ticket automation v1';
        CREATE INDEX IF NOT EXISTS feedback_quality_tickets_pending_idx
            ON "Feedback".quality_tickets (next_attempt_at,response_id) WHERE state IN ('pending','failed');
        REVOKE ALL ON "Feedback".quality_tickets FROM PUBLIC;
COMMIT;

-- Read-only verification: must return true.
SELECT to_regclass('"Feedback".quality_tickets') IS NOT NULL AS quality_ticket_table_ready;
