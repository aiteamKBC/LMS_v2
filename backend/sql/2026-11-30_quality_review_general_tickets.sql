-- Apply only to the verified Ticketing database after the feedback general-ticket
-- constraint is installed. This permits the same restricted identity for saved
-- Quality reviews while preserving every other general-ticket requirement.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

DO $$
DECLARE
    current_comment text;
BEGIN
    IF to_regclass('public.tickets') IS NULL THEN
        RAISE EXCEPTION 'Expected Ticketing table is missing';
    END IF;
    SELECT obj_description(oid, 'pg_constraint') INTO current_comment
    FROM pg_constraint
    WHERE conrelid = 'public.tickets'::regclass
      AND conname = 'tickets_general_quality_identity_check';
    IF current_comment = 'LMS general feedback and Quality review ticket identity v2' THEN
        RETURN;
    END IF;
    IF current_comment IS DISTINCT FROM 'LMS general feedback Quality ticket identity v1' THEN
        RAISE EXCEPTION 'The Ticketing general Quality constraint is not the expected version';
    END IF;

    ALTER TABLE public.tickets DROP CONSTRAINT tickets_general_quality_identity_check;
    ALTER TABLE public.tickets ADD CONSTRAINT tickets_general_quality_identity_check
        CHECK (learner_id IS NOT NULL OR (
            assigned_team = 'Quality Team'
            AND submitted_for_learner_id IS NULL AND conversation_id IS NULL
            AND can_show_conversation IS FALSE AND can_receive_chat IS FALSE
            AND COALESCE(
                metadata->>'source' = 'lms'
                AND metadata->>'requester_source' IN ('feedback', 'quality_review')
                AND metadata->>'requester_role' IN ('guest', 'anonymous')
                AND metadata->>'assigned_team' = 'Quality Team'
                AND metadata->>'lms_ticket_id' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
                FALSE)
        ));
    COMMENT ON CONSTRAINT tickets_general_quality_identity_check ON public.tickets
        IS 'LMS general feedback and Quality review ticket identity v2';
END;
$$;
COMMIT;
