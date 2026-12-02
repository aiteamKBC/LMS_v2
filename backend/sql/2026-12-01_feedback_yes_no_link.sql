-- Alternative to migration engagement_api.0019_feedback_yes_no_link; safe to rerun.
-- Run on the same LMS database as 2026-09-20_feedback_forms.sql.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $$ DECLARE constraint_row record;
BEGIN
  FOR constraint_row IN
    SELECT conname FROM pg_constraint
    WHERE conrelid = '"Feedback".feedback_questions'::regclass AND contype = 'c'
      AND conkey = ARRAY[(SELECT attnum FROM pg_attribute
        WHERE attrelid = '"Feedback".feedback_questions'::regclass
          AND attname = 'question_type')]::smallint[]
  LOOP
    EXECUTE format('ALTER TABLE "Feedback".feedback_questions DROP CONSTRAINT %I', constraint_row.conname);
  END LOOP;
  ALTER TABLE "Feedback".feedback_questions ADD CONSTRAINT feedback_question_type_check
    CHECK (question_type IN ('short_text','long_text','yes_no','yes_no_link','single_choice',
      'multiple_choice','dropdown','rating','likert','number','date','name','email','photo_upload'));
END $$;
COMMIT;

SELECT conname, pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE conrelid = '"Feedback".feedback_questions'::regclass
  AND conname = 'feedback_question_type_check';
