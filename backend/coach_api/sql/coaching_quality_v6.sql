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
