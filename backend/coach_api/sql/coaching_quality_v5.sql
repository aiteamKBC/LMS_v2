-- Completed Quality reviews with at least one Red rating get one durable
-- Quality Team ticket job, either when completed or by an explicit backfill.
CREATE TABLE IF NOT EXISTS lms_quality.review_ticket (
  review_id uuid PRIMARY KEY REFERENCES lms_quality.review(id) ON DELETE RESTRICT,
  ticket_id uuid NOT NULL UNIQUE,
  state varchar(20) NOT NULL DEFAULT 'pending'
    CHECK (state IN ('pending','synced','failed')),
  attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  error text NOT NULL DEFAULT '',
  ticket_data jsonb NOT NULL DEFAULT '{}'::jsonb,
  requested_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  next_attempt_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS lms_quality_review_ticket_pending
  ON lms_quality.review_ticket (next_attempt_at,review_id)
  WHERE state IN ('pending','failed');
COMMENT ON TABLE lms_quality.review_ticket IS 'LMS Quality review ticket automation v1; qualifying completions and explicit backfill';
REVOKE ALL ON lms_quality.review_ticket FROM PUBLIC;
