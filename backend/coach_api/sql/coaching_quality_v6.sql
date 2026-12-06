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

-- One monthly Coach Effectiveness email per coach. Reserve before calling the
-- mail provider; an uncertain provider response must not trigger an automatic
-- duplicate on the next scheduler wake.
CREATE TABLE IF NOT EXISTS lms_quality.monthly_effectiveness_email (
  month date NOT NULL,
  coach_email text NOT NULL,
  as_of timestamptz NOT NULL,
  state varchar(16) NOT NULL DEFAULT 'sending'
    CHECK (state IN ('sending', 'accepted', 'uncertain')),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  sent_at timestamptz,
  PRIMARY KEY (month, coach_email)
);
COMMENT ON TABLE lms_quality.monthly_effectiveness_email IS
  'Monthly Coach Effectiveness email claims; provider ambiguity is never auto-retried';
REVOKE ALL ON lms_quality.monthly_effectiveness_email FROM PUBLIC;
