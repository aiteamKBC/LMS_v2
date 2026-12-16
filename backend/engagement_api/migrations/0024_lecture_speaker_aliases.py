"""Allow an explicitly verified staff display alias within one teaching group."""
from django.db import migrations


DDL = """
    SET LOCAL lock_timeout = '4s';
    SET LOCAL statement_timeout = '15s';
    DO $$ BEGIN
        IF to_regclass('"Feedback".lecture_speaker_aliases') IS NOT NULL AND
           obj_description(to_regclass('"Feedback".lecture_speaker_aliases'), 'pg_class')
               IS DISTINCT FROM 'LMS group lecturer aliases v1' THEN
            RAISE EXCEPTION 'Unrecognised lecture speaker aliases table';
        END IF;
    END; $$;
    CREATE TABLE IF NOT EXISTS "Feedback".lecture_speaker_aliases (
        group_id varchar(255) NOT NULL CHECK (btrim(group_id) <> ''),
        staff_id bigint NOT NULL CHECK (staff_id > 0),
        identity_digest varchar(64) NOT NULL CHECK (identity_digest ~ '^[a-f0-9]{64}$'),
        display_name varchar(255) NOT NULL CHECK (btrim(display_name) <> '' AND position('@' in display_name)=0),
        source_delivery_id bigint NOT NULL REFERENCES "Feedback".lecture_attribution(delivery_id) ON DELETE CASCADE,
        enabled boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (group_id, staff_id, identity_digest)
    );
    COMMENT ON TABLE "Feedback".lecture_speaker_aliases IS 'LMS group lecturer aliases v1';
    REVOKE ALL ON "Feedback".lecture_speaker_aliases FROM PUBLIC;
"""


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Lecturer aliases require the default PostgreSQL database.')
    schema_editor.execute(DDL, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0023_lecture_mail')]
    operations = [migrations.RunPython(install)]
