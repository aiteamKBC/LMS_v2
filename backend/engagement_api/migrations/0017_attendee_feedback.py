"""Add independent attendee rosters without rewriting event or response history."""
from django.db import migrations, models
import django.db.models.deletion

SQL = '''
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $$ DECLARE constraint_row record;
BEGIN
  FOR constraint_row IN SELECT conname FROM pg_constraint
    WHERE conrelid = '"Feedback".feedback_forms'::regclass AND contype = 'c'
      AND pg_get_constraintdef(oid) LIKE '%form_type%'
  LOOP
    EXECUTE format('ALTER TABLE "Feedback".feedback_forms DROP CONSTRAINT %I', constraint_row.conname);
  END LOOP;
  ALTER TABLE "Feedback".feedback_forms ADD CONSTRAINT feedback_form_type_check
    CHECK (form_type IN ('general','post_lecture','post_event','event_rsvp','post_mcm_review',
      'post_progress_review','post_progress_review_employer','post_epa_review','mid_module','end_module','attendee_feedback'));
END $$;
ALTER TABLE "Feedback".feedback_event_recipients
  ALTER COLUMN event_id DROP NOT NULL,
  ADD COLUMN IF NOT EXISTS form_id bigint REFERENCES "Feedback".feedback_forms(id) ON DELETE RESTRICT,
  ADD COLUMN IF NOT EXISTS organization varchar(255) NOT NULL DEFAULT '';
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = '"Feedback".feedback_event_recipients'::regclass
                 AND conname = 'feedback_recipient_one_source') THEN
    ALTER TABLE "Feedback".feedback_event_recipients ADD CONSTRAINT feedback_recipient_one_source
      CHECK ((event_id IS NULL) <> (form_id IS NULL));
  END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS feedback_attendee_recipient_email_unique
  ON "Feedback".feedback_event_recipients (form_id, lower(attendee_email)) WHERE form_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS feedback_attendee_pending_idx
  ON "Feedback".feedback_event_recipients (form_id, invite_status) WHERE form_id IS NOT NULL;
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return  # The isolated test runner provisions unmanaged tables explicitly.
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Online Event Feedback requires the canonical PostgreSQL default database.')
    schema_editor.execute(SQL, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0016_feedback_quality_tickets')]
    operations = [
        migrations.AlterField(model_name='feedbackform', name='form_type',
            field=models.CharField(max_length=40, default='general', choices=[
                ('general', 'General'), ('post_lecture', 'Live Sessions Feedback'),
                ('post_event', 'Post-event'), ('event_rsvp', 'Event RSVP'),
                ('attendee_feedback', 'Online Event Feedback'), ('post_mcm_review', 'MCM Feedback'),
                ('post_progress_review', 'Progress Review Feedback'), ('post_epa_review', 'EPA Feedback'),
                ('post_progress_review_employer', 'Progress Review – Employer Feedback'),
                ('mid_module', 'Wellbeing'), ('end_module', 'End-module Feedback')])),
        migrations.AlterField(model_name='feedbackeventrecipient', name='event',
            field=models.ForeignKey(to='engagement_api.event', db_column='event_id',
                on_delete=django.db.models.deletion.PROTECT, related_name='feedback_recipients', null=True, blank=True)),
        migrations.AddField(model_name='feedbackeventrecipient', name='form',
            field=models.ForeignKey(to='engagement_api.feedbackform', db_column='form_id',
                on_delete=django.db.models.deletion.PROTECT, related_name='attendee_recipients', null=True, blank=True)),
        migrations.AddField(model_name='feedbackeventrecipient', name='organization',
            field=models.CharField(max_length=255, default='', blank=True)),
        migrations.RunPython(install, migrations.RunPython.noop),
    ]
