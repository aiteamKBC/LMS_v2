"""Opt-in cutover for the deployed lecture mailer. This migration enables no mail."""
from django.db import migrations


DDL = """
    SET LOCAL lock_timeout = '4s';
    SET LOCAL statement_timeout = '15s';
    DO $$ BEGIN
        IF to_regclass('"Feedback".lecture_mail_activation') IS NOT NULL AND
           obj_description(to_regclass('"Feedback".lecture_mail_activation'), 'pg_class')
               IS DISTINCT FROM 'LMS confirmed lecture mail v1' THEN
            RAISE EXCEPTION 'Unrecognised lecture mail activation table';
        END IF;
    END; $$;
    CREATE TABLE IF NOT EXISTS "Feedback".lecture_mail_activation (
        singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
        enabled boolean NOT NULL DEFAULT false,
        starts_at timestamptz NOT NULL,
        origin text NOT NULL
    );
    COMMENT ON TABLE "Feedback".lecture_mail_activation IS 'LMS confirmed lecture mail v1';
    REVOKE ALL ON "Feedback".lecture_mail_activation FROM PUBLIC;
"""


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('The lecture mailer requires the default PostgreSQL database.')
    schema_editor.execute(DDL, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0022_lecture_attribution')]
    operations = [migrations.RunPython(install)]
