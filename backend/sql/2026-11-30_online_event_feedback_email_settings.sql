-- Run after 2026-11-30_attendee_feedback.sql on the same LMS database.
-- Alternative to migration engagement_api.0018_attendee_email_settings; safe to rerun.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $$ BEGIN
  IF to_regclass('"Feedback".attendee_email_settings') IS NOT NULL
     AND obj_description(to_regclass('"Feedback".attendee_email_settings'), 'pg_class')
         IS DISTINCT FROM 'LMS Online Event Feedback email settings v1' THEN
    RAISE EXCEPTION 'An unrecognized Feedback attendee_email_settings table already exists';
  END IF;
END $$;
CREATE TABLE IF NOT EXISTS "Feedback".attendee_email_settings (
  form_id bigint PRIMARY KEY REFERENCES "Feedback".feedback_forms(id) ON DELETE CASCADE,
  subject varchar(255) NOT NULL CHECK (length(btrim(subject)) BETWEEN 1 AND 255
    AND position(chr(10) in subject) = 0 AND position(chr(13) in subject) = 0),
  body text NOT NULL CHECK (length(btrim(body)) BETWEEN 1 AND 10000),
  updated_by varchar(255) NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE "Feedback".attendee_email_settings IS 'LMS Online Event Feedback email settings v1';
REVOKE ALL ON "Feedback".attendee_email_settings FROM PUBLIC;

COMMIT;

SELECT column_name, data_type FROM information_schema.columns
WHERE table_schema = 'Feedback' AND table_name = 'attendee_email_settings'
ORDER BY ordinal_position;
