"""Keep invitations with unknown email outcomes out of bulk retries."""
from django.db import migrations


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Default PostgreSQL database required')
    schema_editor.execute('''
        SET LOCAL lock_timeout='4s';
        ALTER TABLE "Feedback".feedback_event_recipients
          DROP CONSTRAINT IF EXISTS feedback_event_recipients_invite_status_check,
          ADD CONSTRAINT feedback_event_recipients_invite_status_check
            CHECK (invite_status IN ('pending','sent','failed','uncertain'));
        ALTER TABLE "Feedback".event_rsvp_recipients
          DROP CONSTRAINT IF EXISTS event_rsvp_recipients_invite_status_check,
          ADD CONSTRAINT event_rsvp_recipients_invite_status_check
            CHECK (invite_status IN ('pending','sent','failed','uncertain'));
    ''', params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0030_worker_clocks')]
    operations = [migrations.RunPython(install)]
