"""Remember when a sender deleted a message. Its text is kept, but no longer shown."""
from django.db import migrations, models


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        message = apps.get_model('messaging', 'Message')
        schema_editor.add_field(message, message._meta.get_field('deleted_at'))


def remove(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        # The state before this migration has no such field, so name the column.
        schema_editor.execute('ALTER TABLE messaging.messages DROP COLUMN deleted_at')


class Migration(migrations.Migration):

    dependencies = [('messaging', '0002_message_reply_to_id')]

    operations = [
        # State first, so the step below sees the new field. SQLite test builds have no table to change.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AddField(model_name='message', name='deleted_at', field=models.DateTimeField(null=True)),
        ]),
        migrations.RunPython(install, remove),
    ]
