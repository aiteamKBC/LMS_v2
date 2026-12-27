"""Opt-in notification subscriptions. No provider calls or changes to current jobs."""
from django.db import migrations


DDL = """
SET LOCAL lock_timeout='4s';
SET LOCAL statement_timeout='20s';
DO $$ DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY[to_regclass('"Feedback".graph_discovery'),
                                     to_regclass('"Feedback".graph_watches'),
                                     to_regclass('"Feedback".calendar_hints')] LOOP
        IF relation IS NOT NULL AND obj_description(relation, 'pg_class')
            IS DISTINCT FROM 'LMS Graph watches v1' THEN
            RAISE EXCEPTION 'Unrecognised Graph notification table';
        END IF;
    END LOOP;
END; $$;
CREATE TABLE IF NOT EXISTS "Feedback".graph_discovery (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    next_scan timestamptz NOT NULL DEFAULT now()
);
INSERT INTO "Feedback".graph_discovery(singleton) VALUES (true) ON CONFLICT DO NOTHING;
COMMENT ON TABLE "Feedback".graph_discovery IS 'LMS Graph watches v1';
REVOKE ALL ON "Feedback".graph_discovery FROM PUBLIC;
CREATE TABLE IF NOT EXISTS "Feedback".graph_watches (
    watch_key varchar(64) PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('calls','calendar')),
    binding text NOT NULL,
    subscription_id uuid UNIQUE NOT NULL,
    state_hash varchar(64) NOT NULL,
    expires_at timestamptz NOT NULL,
    renew_at timestamptz NOT NULL,
    compare_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS "Feedback".calendar_hints (
    owner_hash varchar(64) NOT NULL,
    event_hash varchar(64) NOT NULL,
    version_hash varchar(64) NOT NULL,
    due_at timestamptz,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_hash, event_hash)
);
CREATE INDEX IF NOT EXISTS calendar_hints_pending ON "Feedback".calendar_hints(due_at)
    WHERE due_at IS NOT NULL;
COMMENT ON TABLE "Feedback".graph_watches IS 'LMS Graph watches v1';
COMMENT ON TABLE "Feedback".calendar_hints IS 'LMS Graph watches v1';
REVOKE ALL ON "Feedback".graph_watches, "Feedback".calendar_hints FROM PUBLIC;
"""


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Default PostgreSQL database required')
    schema_editor.execute(DDL, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0026_lecture_visitors')]
    operations = [migrations.RunPython(install)]
