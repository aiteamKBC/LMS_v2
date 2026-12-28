"""One decision per feedback delivery. Keep the original timetable label for audit."""
from django.db import migrations


DDL = '''
    SET LOCAL lock_timeout = '4s';
    SET LOCAL statement_timeout = '20s';
    DO $$ BEGIN
        IF to_regclass('"Feedback".lecture_attribution') IS NOT NULL AND
           obj_description(to_regclass('"Feedback".lecture_attribution'), 'pg_class')
               IS DISTINCT FROM 'LMS lecture feedback attribution v1' THEN
            RAISE EXCEPTION 'Unrecognised lecture attribution table';
        END IF;
    END; $$;
    CREATE TABLE IF NOT EXISTS "Feedback".lecture_attribution (
        delivery_id bigint PRIMARY KEY REFERENCES "Feedback".feedback_deliveries(id) ON DELETE CASCADE,
        scheduled_name varchar(255) NOT NULL,
        state varchar(16) NOT NULL CHECK (state IN ('pending','review','verified','confirmed')),
        reason varchar(64) NOT NULL,
        resolved_name varchar(255) NOT NULL DEFAULT '',
        revision integer NOT NULL DEFAULT 1,
        reviewed_by bigint,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        next_check_at timestamptz,
        CHECK ((state IN ('verified','confirmed')) = (btrim(resolved_name) <> '')),
        CHECK ((state = 'confirmed') = (reviewed_by IS NOT NULL))
    );
    COMMENT ON TABLE "Feedback".lecture_attribution IS 'LMS lecture feedback attribution v1';
    CREATE INDEX IF NOT EXISTS lecture_attribution_recheck
        ON "Feedback".lecture_attribution (next_check_at, delivery_id) WHERE next_check_at IS NOT NULL;
    REVOKE ALL ON "Feedback".lecture_attribution FROM PUBLIC;
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Lecture attribution requires the default LMS PostgreSQL database.')
    schema_editor.execute(DDL, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0021_feedback_qr')]
    operations = [migrations.RunPython(install)]
