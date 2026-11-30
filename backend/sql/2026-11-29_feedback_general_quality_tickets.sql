-- REVIEW/APPLY ONLY against the separately verified Database_ticket_system DB.
-- Not an LMS/default migration. No learner/account rows are created or changed.
-- Portal API/list/detail must support NULL learner_id before enabling this.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

DO $$
BEGIN
    IF to_regclass('public.tickets') IS NULL
       OR to_regclass('public.learners') IS NULL THEN
        RAISE EXCEPTION 'Expected Ticketing schema is missing';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint
               WHERE conrelid='public.tickets'::regclass
                 AND conname='tickets_general_quality_identity_check') THEN
        IF (SELECT obj_description(oid,'pg_constraint') FROM pg_constraint
            WHERE conrelid='public.tickets'::regclass
              AND conname='tickets_general_quality_identity_check')
            IS DISTINCT FROM 'LMS general feedback Quality ticket identity v1' THEN
            RAISE EXCEPTION 'An unrecognized general ticket constraint already exists';
        END IF;
    ELSE
        ALTER TABLE public.tickets ADD CONSTRAINT tickets_general_quality_identity_check
        CHECK (learner_id IS NOT NULL OR (
            assigned_team = 'Quality Team'
            AND submitted_for_learner_id IS NULL AND conversation_id IS NULL
            AND can_show_conversation IS FALSE AND can_receive_chat IS FALSE
            AND COALESCE(
                metadata->>'source' = 'lms'
                AND metadata->>'requester_source' = 'feedback'
                AND metadata->>'requester_role' IN ('guest','anonymous')
                AND metadata->>'assigned_team' = 'Quality Team'
                AND metadata->>'lms_ticket_id' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
                FALSE)
        ));
        COMMENT ON CONSTRAINT tickets_general_quality_identity_check ON public.tickets
            IS 'LMS general feedback Quality ticket identity v1';
    END IF;
END;
$$;
ALTER TABLE public.tickets ALTER COLUMN learner_id DROP NOT NULL;
COMMIT;

-- Read-only verification: learner_id and submitted_for_learner_id must be YES.
SELECT column_name,is_nullable FROM information_schema.columns
WHERE table_schema='public' AND table_name='tickets'
  AND column_name IN ('learner_id','submitted_for_learner_id');
SELECT conname,convalidated FROM pg_constraint
WHERE conrelid='public.tickets'::regclass
  AND conname='tickets_general_quality_identity_check';
