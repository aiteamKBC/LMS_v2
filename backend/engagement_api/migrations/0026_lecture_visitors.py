"""Group-scoped feedback labels only. Do not create staff or login records."""
from django.db import migrations


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Lecture visitors require the default LMS PostgreSQL database.')
    schema_editor.execute("""
        SET LOCAL lock_timeout = '4s';
        SET LOCAL statement_timeout = '20s';
        DO $$ BEGIN
            IF to_regclass('"Feedback".lecture_visitors') IS NOT NULL AND
               obj_description(to_regclass('"Feedback".lecture_visitors'), 'pg_class')
                   IS DISTINCT FROM 'LMS feedback visiting lecturers v1' THEN
                RAISE EXCEPTION 'Unrecognised lecture visitors table';
            END IF;
        END; $$;
        CREATE TABLE IF NOT EXISTS "Feedback".lecture_visitors (
            group_id varchar(255) NOT NULL CHECK (btrim(group_id) <> ''),
            identity_digest varchar(64) NOT NULL CHECK (identity_digest ~ '^[a-f0-9]{64}$'),
            email_digest varchar(64) NOT NULL CHECK (email_digest ~ '^[a-f0-9]{64}$'),
            source_delivery_id bigint NOT NULL REFERENCES "Feedback".lecture_attribution(delivery_id)
                ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (group_id, identity_digest),
            UNIQUE (group_id, email_digest)
        );
        COMMENT ON TABLE "Feedback".lecture_visitors IS 'LMS feedback visiting lecturers v1';
        REVOKE ALL ON "Feedback".lecture_visitors FROM PUBLIC;
    """, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0025_lecture_events')]
    operations = [migrations.RunPython(install)]
