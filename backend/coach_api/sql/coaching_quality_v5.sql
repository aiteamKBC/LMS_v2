-- Completed coaching Quality reviews with at least one Red rating get one
-- durable Quality Team ticket job, when saved or by an explicit backfill.
--
-- Apply order (each step is explicit; none runs on an HTTP request):
--   1. Ticketing DB: backend/sql/2026-11-30_quality_review_general_tickets.sql
--      (lets requester_source='quality_review' general tickets through the
--      tickets_general_quality_identity_check constraint; without it every
--      job stays 'failed').
--   2. Coaching Session DB: manage.py apply_coaching_quality_schema
--      --schema-version 5 --apply (this file). Until it exists, audits still
--      save but no ticket job is queued (a warning is logged).
--   3. Optional: manage.py backfill_quality_review_tickets (preview, then --apply).
--   4. Retries: manage.py process_quality_review_tickets; ticket lists also
--      retry a few due jobs in the background.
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
