"""Pictures of people and groups: which stored picture is the current one."""
from django.db import migrations, models
import django.utils.timezone


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.create_model(apps.get_model('messaging', 'Photo'))


def remove(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute('DROP TABLE messaging.photos')


class Migration(migrations.Migration):

    dependencies = [('messaging', '0008_message_file')]

    operations = [
        # State first, so the step below sees the new model. SQLite test builds have no table to change.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.CreateModel(
                name='Photo',
                fields=[
                    ('key', models.CharField(max_length=80, primary_key=True, serialize=False)),
                    ('photo_id', models.UUIDField(unique=True)),
                    ('changed_by', models.BigIntegerField()),
                    ('changed_at', models.DateTimeField(default=django.utils.timezone.now)),
                ],
                options={'db_table': 'messaging"."photos'},
            ),
        ]),
        migrations.RunPython(install, remove),
    ]
