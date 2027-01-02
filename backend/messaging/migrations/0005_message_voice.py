"""Voice messages: which stored recording a message has, and its length."""
from django.db import migrations, models

FIELDS = ('voice_id', 'voice_seconds', 'voice_digest')


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        message = apps.get_model('messaging', 'Message')
        for name in FIELDS:
            schema_editor.add_field(message, message._meta.get_field(name))


def remove(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        for name in FIELDS:
            schema_editor.execute(f'ALTER TABLE messaging.messages DROP COLUMN {name}')


class Migration(migrations.Migration):

    dependencies = [('messaging', '0004_attachments')]

    operations = [
        # State first, so the step below sees the new fields. SQLite test builds have no table to change.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AddField(model_name='message', name='voice_id', field=models.UUIDField(null=True)),
            migrations.AddField(model_name='message', name='voice_seconds', field=models.SmallIntegerField(null=True)),
            migrations.AddField(model_name='message', name='voice_digest', field=models.CharField(max_length=64, null=True)),
        ]),
        migrations.RunPython(install, remove),
    ]
