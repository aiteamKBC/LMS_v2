"""Documents: which stored file a message has, with its name and size."""
from django.db import migrations, models

FIELDS = ('file_id', 'file_name', 'file_size', 'file_digest')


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

    dependencies = [('messaging', '0007_reactions_favourites')]

    operations = [
        # State first, so the step below sees the new fields. SQLite test builds have no table to change.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AddField(model_name='message', name='file_id', field=models.UUIDField(null=True)),
            migrations.AddField(model_name='message', name='file_name', field=models.CharField(max_length=200, null=True)),
            migrations.AddField(model_name='message', name='file_size', field=models.IntegerField(null=True)),
            migrations.AddField(model_name='message', name='file_digest', field=models.CharField(max_length=64, null=True)),
        ]),
        migrations.RunPython(install, remove),
    ]
