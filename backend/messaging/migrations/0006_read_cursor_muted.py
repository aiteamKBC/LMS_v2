"""Remember which conversations each person muted."""
from django.db import migrations, models


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        cursor = apps.get_model('messaging', 'ReadCursor')
        schema_editor.add_field(cursor, cursor._meta.get_field('muted'))


def remove(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute('ALTER TABLE messaging.read_cursors DROP COLUMN muted')


class Migration(migrations.Migration):

    dependencies = [('messaging', '0005_message_voice')]

    operations = [
        # State first, so the step below sees the new field. SQLite test builds have no table to change.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AddField(model_name='readcursor', name='muted', field=models.BooleanField(db_default=False, default=False)),
        ]),
        migrations.RunPython(install, remove),
    ]
