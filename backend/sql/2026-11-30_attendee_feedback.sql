-- Alternative to Django migration engagement_api.0017_attendee_feedback.
-- Apply only to the verified intended database. Preserve existing event/response history.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $$ DECLARE constraint_row record;
BEGIN
  FOR constraint_row IN SELECT conname FROM pg_constraint
    WHERE conrelid = '"Feedback".feedback_forms'::regclass AND contype = 'c'
      AND pg_get_constraintdef(oid) LIKE '%form_type%'
  LOOP
    EXECUTE format('ALTER TABLE "Feedback".feedback_forms DROP CONSTRAINT %I', constraint_row.conname);
  END LOOP;
  ALTER TABLE "Feedback".feedback_forms ADD CONSTRAINT feedback_form_type_check
    CHECK (form_type IN ('general','post_lecture','post_event','event_rsvp','post_mcm_review',
      'post_progress_review','post_progress_review_employer','post_epa_review','mid_module','end_module','attendee_feedback'));
END $$;
ALTER TABLE "Feedback".feedback_event_recipients
  ALTER COLUMN event_id DROP NOT NULL,
  ADD COLUMN IF NOT EXISTS form_id bigint REFERENCES "Feedback".feedback_forms(id) ON DELETE RESTRICT,
  ADD COLUMN IF NOT EXISTS organization varchar(255) NOT NULL DEFAULT '';
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = '"Feedback".feedback_event_recipients'::regclass
                 AND conname = 'feedback_recipient_one_source') THEN
    ALTER TABLE "Feedback".feedback_event_recipients ADD CONSTRAINT feedback_recipient_one_source
      CHECK ((event_id IS NULL) <> (form_id IS NULL));
  END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS feedback_attendee_recipient_email_unique
  ON "Feedback".feedback_event_recipients (form_id, lower(attendee_email)) WHERE form_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS feedback_attendee_pending_idx
  ON "Feedback".feedback_event_recipients (form_id, invite_status) WHERE form_id IS NOT NULL;

COMMIT;

-- Read-only verification
SELECT column_name, is_nullable FROM information_schema.columns
WHERE table_schema = 'Feedback' AND table_name = 'feedback_event_recipients'
  AND column_name IN ('event_id', 'form_id', 'organization')
ORDER BY column_name;

-- After a successful run, both values should be true.
SELECT
  EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = '"Feedback".feedback_forms'::regclass
      AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%attendee_feedback%'
  ) AS attendee_type_enabled,
  EXISTS (
    SELECT 1 FROM pg_indexes
    WHERE schemaname = 'Feedback'
      AND indexname = 'feedback_attendee_recipient_email_unique'
  ) AS unique_attendee_email_index;
