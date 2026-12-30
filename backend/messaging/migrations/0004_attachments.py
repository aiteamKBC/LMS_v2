"""Pictures in messages: how many each message has, and one row for each picture."""
import uuid

import django.db.models.deletion
from django.db import migrations, models


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        message = apps.get_model('messaging', 'Message')
        schema_editor.add_field(message, message._meta.get_field('image_count'))
        schema_editor.create_model(apps.get_model('messaging', 'Attachment'))


def remove(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute('DROP TABLE messaging.attachments')
        schema_editor.execute('ALTER TABLE messaging.messages DROP COLUMN image_count')


class Migration(migrations.Migration):

    dependencies = [('messaging', '0003_message_deleted_at')]

    operations = [
        # State first, so the step below sees the new models. SQLite test builds have no table to change.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AddField(model_name='message', name='image_count', field=models.SmallIntegerField(db_default=0, default=0)),
            migrations.CreateModel(
                name='Attachment',
                fields=[
                    ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                    ('position', models.SmallIntegerField()),
                    ('width', models.IntegerField()),
                    ('height', models.IntegerField()),
                    ('digest', models.CharField(max_length=64)),
                    ('message', models.ForeignKey(db_index=False, on_delete=django.db.models.deletion.PROTECT,
                                                  related_name='images', to='messaging.message')),
                ],
                options={
                    'db_table': 'messaging"."attachments',
                    'constraints': [models.UniqueConstraint(fields=('message', 'position'), name='messaging_attachment_order')],
                },
            ),
        ]),
        migrations.RunPython(install, remove),
    ]
