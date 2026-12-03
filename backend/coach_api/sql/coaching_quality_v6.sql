-- Teaching observations opened from a verified calendar meeting cover the
-- whole session, just as module lecture observations cover the whole class.
-- Keep real learner identities mandatory for all coaching reviews.
ALTER TABLE lms_quality.review DROP CONSTRAINT IF EXISTS quality_review_subject;
ALTER TABLE lms_quality.review ADD CONSTRAINT quality_review_subject CHECK (
  (coalesce(payload->>'scope','coaching')='teaching'
   AND learner_id IS NULL AND learner_name IS NULL
   AND coalesce(payload->>'reviewType','')='FORM_TEACHING'
   AND (payload->'lecture'->>'occurrenceId' IS NOT NULL
        OR (payload->>'lecture' IS NULL AND NULLIF(payload->'meeting'->>'id','') IS NOT NULL)))
  OR (coalesce(payload->>'scope','coaching')='coaching'
      AND learner_id IS NOT NULL AND learner_name IS NOT NULL)
);
