"""Additive, opt-in event inbox. No Graph, mail or storage operations on install."""
from django.db import migrations


DDL = """
SET LOCAL lock_timeout = '4s';
SET LOCAL statement_timeout = '20s';
DO $$ BEGIN
    IF to_regclass('"Feedback".lecture_runtime') IS NOT NULL AND
       obj_description(to_regclass('"Feedback".lecture_runtime'),'pg_class')
         IS DISTINCT FROM 'LMS lecture events v1' THEN
       RAISE EXCEPTION 'Unrecognised lecture runtime';
    END IF;
END; $$;
CREATE TABLE IF NOT EXISTS "Feedback".lecture_runtime (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    events_on boolean NOT NULL DEFAULT false,
    mail_on boolean NOT NULL DEFAULT false,
    graph_on boolean NOT NULL DEFAULT false,
    queue_name varchar(80) NOT NULL DEFAULT '',
    next_sweep timestamptz NOT NULL DEFAULT now(),
    next_renewal timestamptz NOT NULL DEFAULT now(),
    next_mail timestamptz NOT NULL DEFAULT now(),
    mail_owner uuid, mail_lease timestamptz,
    last_sweep timestamptz, last_mail timestamptz
);
COMMENT ON TABLE "Feedback".lecture_runtime IS 'LMS lecture events v1';
INSERT INTO "Feedback".lecture_runtime(singleton) VALUES (true) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS "Feedback".lecture_subscriptions (
    meeting_key varchar(64) NOT NULL, series_id varchar(128) NOT NULL,
    kind text NOT NULL CHECK (kind IN ('recordings','transcripts')),
    subscription_id uuid UNIQUE NOT NULL, state_hash varchar(64) NOT NULL,
    expires_at timestamptz NOT NULL, renew_at timestamptz NOT NULL,
    PRIMARY KEY(meeting_key,kind)
);
CREATE TABLE IF NOT EXISTS "Feedback".lecture_events (
    event_key varchar(64) PRIMARY KEY,
    series_id varchar(128) NOT NULL,
    kind text NOT NULL CHECK (kind IN ('graph','bunny','lifecycle')),
    asset_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    dispatched_at timestamptz,
    completed_at timestamptz,
    CHECK ((kind = 'bunny') = (asset_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS lecture_events_waiting ON "Feedback".lecture_events(created_at)
    WHERE completed_at IS NULL;
REVOKE ALL ON "Feedback".lecture_runtime, "Feedback".lecture_subscriptions, "Feedback".lecture_events FROM PUBLIC;

CREATE OR REPLACE FUNCTION "Feedback".wake_lecture_mail() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE "Feedback".lecture_runtime SET next_mail=now()
    WHERE singleton AND mail_on AND next_mail>now();
    RETURN NEW;
END;
$$;
CREATE OR REPLACE TRIGGER lecture_decision_mail
AFTER INSERT OR UPDATE OF state, next_check_at ON "Feedback".lecture_attribution
FOR EACH ROW WHEN (NEW.state IN ('pending','verified','confirmed'))
EXECUTE FUNCTION "Feedback".wake_lecture_mail();

CREATE OR REPLACE TRIGGER lecture_recipient_mail
AFTER INSERT ON "Feedback".feedback_delivery_recipients
FOR EACH ROW WHEN (NEW.revoked_at IS NULL AND NEW.public_claimed_at IS NULL)
EXECUTE FUNCTION "Feedback".wake_lecture_mail();
CREATE OR REPLACE TRIGGER lecture_recipient_restored
AFTER UPDATE OF revoked_at ON "Feedback".feedback_delivery_recipients
FOR EACH ROW WHEN (OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS NULL)
EXECUTE FUNCTION "Feedback".wake_lecture_mail();
"""


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Lecture events require the default PostgreSQL database.')
    schema_editor.execute(DDL, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0024_lecture_speaker_aliases')]
    operations = [migrations.RunPython(install)]
