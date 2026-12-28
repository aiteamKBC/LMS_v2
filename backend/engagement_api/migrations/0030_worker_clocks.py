"""Shared deadlines for bounded sweeps and ordinary coach meeting notifications."""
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
            FOREACH relation IN ARRAY ARRAY[to_regclass('"Feedback".worker_clock'),
                                             to_regclass('"Feedback".quality_hints'),
                                             to_regclass('"Feedback".coach_occurrence')] LOOP
                IF relation IS NOT NULL AND obj_description(relation, 'pg_class')
                    IS DISTINCT FROM 'LMS worker deadlines v1' THEN
                    RAISE EXCEPTION 'Unrecognised worker table';
                END IF;
            END LOOP;
        END; $$;
        CREATE TABLE IF NOT EXISTS "Feedback".worker_clock (
            name text PRIMARY KEY, due_at timestamptz NOT NULL DEFAULT now(),
            lease uuid, lease_until timestamptz, generation bigint NOT NULL DEFAULT 0,
            checkpoint jsonb NOT NULL DEFAULT '{}'
        );
        INSERT INTO "Feedback".worker_clock(name) VALUES ('quality'),('closures'),('integrity'),('activity'),('portal')
            ON CONFLICT DO NOTHING;
        CREATE TABLE IF NOT EXISTS "Feedback".quality_hints (
            event_id uuid PRIMARY KEY, ticket_id uuid NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(), completed_at timestamptz
        );
        CREATE INDEX IF NOT EXISTS quality_hint_pending ON "Feedback".quality_hints(received_at,event_id)
            WHERE completed_at IS NULL;
        COMMENT ON TABLE "Feedback".quality_hints IS 'LMS worker deadlines v1';
        REVOKE ALL ON "Feedback".quality_hints FROM PUBLIC;
        CREATE TABLE IF NOT EXISTS "Feedback".coach_occurrence (
            binding text NOT NULL, owner_hash text NOT NULL, event_hash text NOT NULL, link_hash text NOT NULL,
            starts_at timestamptz NOT NULL, ends_at timestamptz NOT NULL,
            refresh_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(owner_hash,event_hash)
        );
        CREATE INDEX IF NOT EXISTS coach_occurrence_binding ON "Feedback".coach_occurrence(binding,ends_at);
        CREATE INDEX IF NOT EXISTS coach_occurrence_expiry ON "Feedback".coach_occurrence(ends_at);
        COMMENT ON TABLE "Feedback".worker_clock IS 'LMS worker deadlines v1';
        COMMENT ON TABLE "Feedback".coach_occurrence IS 'LMS worker deadlines v1';
        REVOKE ALL ON "Feedback".worker_clock, "Feedback".coach_occurrence FROM PUBLIC;
    """, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0029_graph_recovery')]
    operations = [migrations.RunPython(install)]
