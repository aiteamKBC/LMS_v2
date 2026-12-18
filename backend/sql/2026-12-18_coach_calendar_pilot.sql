-- Optional, time-limited trial. No event identifiers or payloads are stored here.
CREATE TABLE "Coach".calendar_notice_pilot (
    singleton boolean PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    subscription_id uuid UNIQUE NOT NULL,
    state_hash char(64) NOT NULL,
    owner_hash char(64) NOT NULL,
    expires_at timestamptz NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    matched_count bigint NOT NULL DEFAULT 0,
    wake_count bigint NOT NULL DEFAULT 0,
    last_match_at timestamptz
);
REVOKE ALL ON "Coach".calendar_notice_pilot FROM PUBLIC;
