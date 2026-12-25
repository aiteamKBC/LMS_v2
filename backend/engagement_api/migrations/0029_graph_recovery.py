"""Durable coalescing, leases and independent retry clocks. No provider operations."""
from django.db import migrations


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Default PostgreSQL database required')
    schema_editor.execute("""
        SET LOCAL lock_timeout='4s';
        SET LOCAL statement_timeout='20s';
        DO $$ DECLARE relation regclass;
        BEGIN
            FOREACH relation IN ARRAY ARRAY[to_regclass('"Feedback".series_refresh'),
                                             to_regclass('"Feedback".graph_watch_health')] LOOP
                IF relation IS NOT NULL AND obj_description(relation, 'pg_class')
                    IS DISTINCT FROM 'LMS Graph recovery v1' THEN
                    RAISE EXCEPTION 'Unrecognised Graph recovery table';
                END IF;
            END LOOP;
        END; $$;
        ALTER TABLE "Feedback".calendar_hints ADD COLUMN IF NOT EXISTS waiting_for text[];
        ALTER TABLE "Feedback".graph_discovery
            ADD COLUMN IF NOT EXISTS roster_scan timestamptz NOT NULL DEFAULT now();
        CREATE TABLE IF NOT EXISTS "Feedback".series_refresh (
            series_id text PRIMARY KEY,
            binding text NOT NULL,
            owner_hash text NOT NULL,
            event_hashes text[] NOT NULL DEFAULT '{}',
            generation bigint NOT NULL DEFAULT 1,
            due_at timestamptz NOT NULL DEFAULT now(),
            lease uuid, lease_until timestamptz,
            attempts integer NOT NULL DEFAULT 0,
            last_success timestamptz, last_failure timestamptz,
            last_notice timestamptz,
            reason text NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS series_refresh_owner ON "Feedback".series_refresh(owner_hash);
        CREATE INDEX IF NOT EXISTS series_refresh_due ON "Feedback".series_refresh(due_at);
        ALTER TABLE "Coach".review_events
            ADD COLUMN IF NOT EXISTS due_at timestamptz NOT NULL DEFAULT now(),
            ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0;
        ALTER TABLE "Feedback".lecture_events
            ADD COLUMN IF NOT EXISTS due_at timestamptz NOT NULL DEFAULT now(),
            ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0;
        CREATE INDEX IF NOT EXISTS graph_review_due ON "Coach".review_events(due_at,created_at)
            WHERE finished_at IS NULL;
        CREATE INDEX IF NOT EXISTS graph_lecture_due ON "Feedback".lecture_events(due_at,created_at)
            WHERE completed_at IS NULL;
        CREATE TABLE IF NOT EXISTS "Feedback".graph_watch_health (
            watch_key text PRIMARY KEY,
            kind text NOT NULL,
            failures integer NOT NULL DEFAULT 0,
            retry_at timestamptz NOT NULL DEFAULT now(),
            last_seen timestamptz NOT NULL DEFAULT now(),
            last_status integer,
            last_alarm timestamptz
        );
        COMMENT ON TABLE "Feedback".series_refresh IS 'LMS Graph recovery v1';
        COMMENT ON TABLE "Feedback".graph_watch_health IS 'LMS Graph recovery v1';
        REVOKE ALL ON "Feedback".series_refresh, "Feedback".graph_watch_health FROM PUBLIC;
    """, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0028_review_change_indexes'), ('coach_api', '0043_review_automation')]
    operations = [migrations.RunPython(install)]
