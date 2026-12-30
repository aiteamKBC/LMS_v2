"""Remember which message a message answers. Existing messages answer none."""
from django.db import migrations, models


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        message = apps.get_model('messaging', 'Message')
        schema_editor.add_field(message, message._meta.get_field('reply_to_id'))


def remove(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        # The state before this migration has no such field, so name the column.
        schema_editor.execute('ALTER TABLE messaging.messages DROP COLUMN reply_to_id')


class Migration(migrations.Migration):

    dependencies = [('messaging', '0001_initial')]

    operations = [
        # State first, so the step below sees the new field. SQLite test builds have no table to change.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AddField(model_name='message', name='reply_to_id', field=models.BigIntegerField(null=True)),
        ]),
        migrations.RunPython(install, remove),
    ]
