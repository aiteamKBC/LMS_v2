-- Apply once in a transaction as the owner after checking the LMS target.
-- Only a successful, leased completion can enter this compatibility path.
-- A legacy worker can otherwise replace the four-hour interval on completion.
SET LOCAL lock_timeout = '3s';

CREATE FUNCTION "Coach".historical_recording_interval() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    ends_at timestamptz;
    end_text text := NEW.context->>'end';
BEGIN
    -- Keep the same aware-time requirement used by recordings_calendar._instant.
    IF end_text IS NULL OR end_text !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})$' THEN
        RETURN NEW;
    END IF;
    BEGIN
        ends_at := end_text::timestamptz;
    EXCEPTION WHEN data_exception THEN
        -- Ambiguous or invalid context still follows normal worker scheduling.
        RETURN NEW;
    END;
    IF ends_at <= NEW.last_success_at - interval '48 hours'
       AND (NEW.kind = 'attendance' OR ends_at > NEW.last_success_at - interval '168 hours') THEN
        NEW.next_run_at := NEW.last_success_at + interval '4 hours';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER historical_recording_interval
BEFORE UPDATE OF last_success_at, next_run_at ON "Coach".coaching_recording_job
FOR EACH ROW WHEN (
    OLD.state = 'running' AND OLD.claim IS NOT NULL AND OLD.lease_until IS NOT NULL
    AND NEW.state = 'idle' AND NEW.claim IS NULL AND NEW.lease_until IS NULL
    AND NEW.context = OLD.context AND NEW.kind = OLD.kind AND NEW.key = OLD.key AND NEW.owner_email = OLD.owner_email
    AND NEW.error_code = '' AND NEW.attempts = 0
    AND NEW.last_success_at IS DISTINCT FROM OLD.last_success_at
    AND NEW.updated_at = NEW.last_success_at
    AND (
        (NEW.kind = 'attendance' AND NEW.result ? 'reportCount'
         AND NEW.next_run_at - NEW.last_success_at IN (interval '5 minutes', interval '1 hour'))
        OR
        (NEW.kind = 'evidence' AND NEW.result ? 'artifacts'
         AND NEW.next_run_at - NEW.last_success_at = interval '1 hour')
    )
) EXECUTE FUNCTION "Coach".historical_recording_interval();
