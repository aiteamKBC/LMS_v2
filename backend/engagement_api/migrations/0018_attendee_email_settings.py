"""Persist invitation subject and message for each independent feedback form."""
from django.db import migrations, models
import django.db.models.deletion

SQL = '''
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $$ BEGIN
  IF to_regclass('"Feedback".attendee_email_settings') IS NOT NULL
     AND obj_description(to_regclass('"Feedback".attendee_email_settings'), 'pg_class')
         IS DISTINCT FROM 'LMS Online Event Feedback email settings v1' THEN
    RAISE EXCEPTION 'An unrecognized Feedback attendee_email_settings table already exists';
  END IF;
END $$;
CREATE TABLE IF NOT EXISTS "Feedback".attendee_email_settings (
  form_id bigint PRIMARY KEY REFERENCES "Feedback".feedback_forms(id) ON DELETE CASCADE,
  subject varchar(255) NOT NULL CHECK (length(btrim(subject)) BETWEEN 1 AND 255
    AND position(chr(10) in subject) = 0 AND position(chr(13) in subject) = 0),
  body text NOT NULL CHECK (length(btrim(body)) BETWEEN 1 AND 10000),
  updated_by varchar(255) NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE "Feedback".attendee_email_settings IS 'LMS Online Event Feedback email settings v1';
REVOKE ALL ON "Feedback".attendee_email_settings FROM PUBLIC;
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return  # The isolated runner creates the unmanaged table explicitly.
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Email settings require the canonical PostgreSQL default database.')
    schema_editor.execute(SQL, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0017_attendee_feedback')]
    operations = [
        migrations.CreateModel(name='FeedbackAttendeeEmailSetting', fields=[
            ('form', models.OneToOneField(to='engagement_api.feedbackform', primary_key=True,
                db_column='form_id', on_delete=django.db.models.deletion.CASCADE,
                related_name='attendee_email_setting', serialize=False)),
            ('subject', models.CharField(max_length=255)),
            ('body', models.TextField()),
            ('updated_by', models.CharField(max_length=255)),
            ('updated_at', models.DateTimeField(auto_now=True)),
        ], options={'db_table': 'Feedback"."attendee_email_settings', 'managed': False}),
        migrations.RunPython(install, migrations.RunPython.noop),
    ]
