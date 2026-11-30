-- FC-03 prepared deployment operation. NOT EXECUTED on Development/Production.
-- Canonical Free Course quiz attempts have free_component_ref and do not affect
-- Main Monthly Actual. Legacy/main attempts keep the existing invalidation rule.
BEGIN;

DO $guard$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema='Learner' AND table_name='subject_activity_attempts'
          AND column_name='free_component_ref'
    ) THEN
        RAISE EXCEPTION 'FC-03 stopped: free_component_ref is missing';
    END IF;
    IF (SELECT count(*) FROM pg_trigger
        WHERE tgrelid='"Learner".subject_activity_attempts'::regclass
          AND NOT tgisinternal AND tgfoid='"Learner".monthly_actual_event_11()'::regprocedure) <> 3 THEN
        RAISE EXCEPTION 'FC-03 stopped: expected three monthly_actual_event_11 triggers';
    END IF;
END
$guard$;

CREATE OR REPLACE FUNCTION "Learner".monthly_actual_event_11()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
DECLARE
    owner_ids bigint[];
BEGIN
    IF TG_OP='INSERT' THEN
        WITH changed AS (
            SELECT id,enrolment_id,aptem_id,group_id,activity_id,definition,
                   completed,score_percent,submitted_at,learner_id
            FROM new_rows
            WHERE free_component_ref IS NULL
        ), owners AS (
            SELECT learner_id FROM changed
            UNION
            SELECT learner.id
            FROM changed
            JOIN "Learner".learners learner
              ON learner.enrolment_id=changed.enrolment_id
             AND learner.aptem_id=changed.aptem_id
        )
        SELECT array_agg(DISTINCT learner_id ORDER BY learner_id)
        INTO owner_ids FROM owners WHERE learner_id IS NOT NULL;
    ELSIF TG_OP='DELETE' THEN
        WITH changed AS (
            SELECT id,enrolment_id,aptem_id,group_id,activity_id,definition,
                   completed,score_percent,submitted_at,learner_id
            FROM old_rows
            WHERE free_component_ref IS NULL
        ), owners AS (
            SELECT learner_id FROM changed
            UNION
            SELECT learner.id
            FROM changed
            JOIN "Learner".learners learner
              ON learner.enrolment_id=changed.enrolment_id
             AND learner.aptem_id=changed.aptem_id
        )
        SELECT array_agg(DISTINCT learner_id ORDER BY learner_id)
        INTO owner_ids FROM owners WHERE learner_id IS NOT NULL;
    ELSIF TG_OP='UPDATE' THEN
        WITH changed AS (
            (SELECT id,enrolment_id,aptem_id,group_id,activity_id,definition,
                    completed,score_percent,submitted_at,learner_id
             FROM new_rows WHERE free_component_ref IS NULL
             EXCEPT
             SELECT id,enrolment_id,aptem_id,group_id,activity_id,definition,
                    completed,score_percent,submitted_at,learner_id
             FROM old_rows WHERE free_component_ref IS NULL)
            UNION
            (SELECT id,enrolment_id,aptem_id,group_id,activity_id,definition,
                    completed,score_percent,submitted_at,learner_id
             FROM old_rows WHERE free_component_ref IS NULL
             EXCEPT
             SELECT id,enrolment_id,aptem_id,group_id,activity_id,definition,
                    completed,score_percent,submitted_at,learner_id
             FROM new_rows WHERE free_component_ref IS NULL)
        ), owners AS (
            SELECT learner_id FROM changed
            UNION
            SELECT learner.id
            FROM changed
            JOIN "Learner".learners learner
              ON learner.enrolment_id=changed.enrolment_id
             AND learner.aptem_id=changed.aptem_id
        )
        SELECT array_agg(DISTINCT learner_id ORDER BY learner_id)
        INTO owner_ids FROM owners WHERE learner_id IS NOT NULL;
    END IF;

    IF coalesce(cardinality(owner_ids),0)>0 THEN
        PERFORM "Learner".invalidate_monthly_actuals(owner_ids);
    END IF;
    RETURN NULL;
END
$function$;

DO $verify$
DECLARE
    definition text := pg_get_functiondef('"Learner".monthly_actual_event_11()'::regprocedure);
BEGIN
    IF definition NOT LIKE '%free_component_ref IS NULL%'
       OR definition NOT LIKE '%invalidate_monthly_actuals(owner_ids)%' THEN
        RAISE EXCEPTION 'FC-03 verification failed: invalidation boundary is absent';
    END IF;
    IF (SELECT count(*) FROM pg_trigger
        WHERE tgrelid='"Learner".subject_activity_attempts'::regclass
          AND NOT tgisinternal AND tgfoid='"Learner".monthly_actual_event_11()'::regprocedure) <> 3 THEN
        RAISE EXCEPTION 'FC-03 verification failed: trigger wiring changed';
    END IF;
END
$verify$;

COMMIT;
