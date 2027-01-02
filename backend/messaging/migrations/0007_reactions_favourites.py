"""Emoji reactions to messages, and each person's favourite conversations."""
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        cursor, message = apps.get_model('messaging', 'ReadCursor'), apps.get_model('messaging', 'Message')
        schema_editor.add_field(cursor, cursor._meta.get_field('favourite'))
        schema_editor.add_field(message, message._meta.get_field('reactions_version'))
        schema_editor.create_model(apps.get_model('messaging', 'Reaction'))


def remove(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute('DROP TABLE messaging.reactions')
        schema_editor.execute('ALTER TABLE messaging.messages DROP COLUMN reactions_version')
        schema_editor.execute('ALTER TABLE messaging.read_cursors DROP COLUMN favourite')


class Migration(migrations.Migration):

    dependencies = [('messaging', '0006_read_cursor_muted')]

    operations = [
        # State first, so the step below sees the new fields. SQLite test builds have no table to change.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AddField(model_name='readcursor', name='favourite', field=models.BooleanField(db_default=False, default=False)),
            migrations.AddField(model_name='message', name='reactions_version', field=models.IntegerField(db_default=0, default=0)),
            migrations.CreateModel(
                name='Reaction',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('account_id', models.BigIntegerField()),
                    ('name', models.CharField(max_length=200)),
                    ('emoji', models.CharField(max_length=16)),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('message', models.ForeignKey(db_index=False, on_delete=django.db.models.deletion.PROTECT, related_name='reactions', to='messaging.message')),
                ],
                options={
                    'db_table': 'messaging"."reactions',
                    'constraints': [models.UniqueConstraint(fields=('message', 'account_id'), name='messaging_one_reaction')],
                },
            ),
        ]),
        migrations.RunPython(install, remove),
    ]
