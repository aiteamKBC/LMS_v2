"""Create the messaging schema and its tables. Nothing existing is changed.

SQLite test builds have no schemas, so they record this migration without tables.
"""
import django.db.models.deletion
import django.utils.timezone
import uuid
from django.db import migrations, models


TABLES = ('Thread', 'Message', 'ReadCursor', 'Block', 'Report')


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    schema_editor.execute('CREATE SCHEMA IF NOT EXISTS messaging')
    for name in TABLES:
        schema_editor.create_model(apps.get_model('messaging', name))


def remove(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    for name in reversed(TABLES):
        schema_editor.delete_model(apps.get_model('messaging', name))
    # Without CASCADE this fails, and rolls back, if anything else was put there.
    schema_editor.execute('DROP SCHEMA messaging')


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.CreateModel(
                name="Thread",
                fields=[
                    (
                        "id",
                        models.UUIDField(
                            default=uuid.uuid4,
                            editable=False,
                            primary_key=True,
                            serialize=False,
                        ),
                    ),
                    ("key", models.CharField(max_length=240, unique=True)),
                    ("kind", models.CharField(max_length=12)),
                    (
                        "group_id",
                        models.CharField(blank=True, db_index=True, max_length=64),
                    ),
                    ("learner_a", models.BigIntegerField(db_index=True, null=True)),
                    ("learner_b", models.BigIntegerField(db_index=True, null=True)),
                    ("coach_id", models.BigIntegerField(db_index=True, null=True)),
                    ("last_message_id", models.BigIntegerField(null=True)),
                    ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                    ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ],
                options={
                    "db_table": 'messaging"."threads',
                },
            ),
            migrations.CreateModel(
                name="ReadCursor",
                fields=[
                    (
                        "id",
                        models.BigAutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    ("account_id", models.BigIntegerField()),
                    ("message_id", models.BigIntegerField(default=0)),
                    (
                        "thread",
                        models.ForeignKey(
                            db_index=False,
                            on_delete=django.db.models.deletion.CASCADE,
                            to="messaging.thread",
                        ),
                    ),
                ],
                options={
                    "db_table": 'messaging"."read_cursors',
                    "constraints": [
                        models.UniqueConstraint(
                            fields=("thread", "account_id"), name="messaging_read_cursor"
                        )
                    ],
                },
            ),
            migrations.CreateModel(
                name="Message",
                fields=[
                    (
                        "id",
                        models.BigAutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    ("account_id", models.BigIntegerField()),
                    ("sender_name", models.CharField(max_length=200)),
                    ("sender_role", models.CharField(max_length=12)),
                    ("body", models.TextField()),
                    ("client_id", models.UUIDField()),
                    ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                    (
                        "thread",
                        models.ForeignKey(
                            db_index=False,
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="messages",
                            to="messaging.thread",
                        ),
                    ),
                ],
                options={
                    "db_table": 'messaging"."messages',
                    "indexes": [
                        models.Index(
                            fields=["thread", "id"], name="messaging_thread_message"
                        ),
                        models.Index(
                            fields=["account_id", "created_at"],
                            name="messaging_sender_recent",
                        ),
                    ],
                    "constraints": [
                        models.UniqueConstraint(
                            fields=("account_id", "client_id"),
                            name="messaging_message_retry",
                        )
                    ],
                },
            ),
            migrations.CreateModel(
                name="Block",
                fields=[
                    (
                        "id",
                        models.BigAutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    ("blocker_id", models.BigIntegerField()),
                    ("blocked_id", models.BigIntegerField(db_index=True)),
                    ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ],
                options={
                    "db_table": 'messaging"."blocks',
                    "constraints": [
                        models.UniqueConstraint(
                            fields=("blocker_id", "blocked_id"), name="messaging_one_block"
                        )
                    ],
                },
            ),
            migrations.CreateModel(
                name="Report",
                fields=[
                    (
                        "id",
                        models.BigAutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    ("account_id", models.BigIntegerField()),
                    ("reporter_name", models.CharField(max_length=200)),
                    ("reason", models.CharField(max_length=20)),
                    ("note", models.CharField(blank=True, max_length=500)),
                    ("body", models.TextField()),
                    ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                    ("closed_at", models.DateTimeField(null=True)),
                    ("closed_by", models.BigIntegerField(null=True)),
                    (
                        "message",
                        models.ForeignKey(
                            db_index=False,
                            on_delete=django.db.models.deletion.PROTECT,
                            to="messaging.message",
                        ),
                    ),
                ],
                options={
                    "db_table": 'messaging"."reports',
                    "constraints": [
                        models.UniqueConstraint(
                            fields=("message", "account_id"), name="messaging_one_report"
                        )
                    ],
                },
            ),
        ]),
        migrations.RunPython(install, remove),
    ]
