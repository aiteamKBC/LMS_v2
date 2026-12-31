import django.db.models.deletion
import django.utils.timezone
import uuid
from importlib import import_module
from django.db import connections, migrations, models


def verify_storage(apps, schema_editor):
    connection = schema_editor.connection
    identity = import_module('learner_api.migrations.0024_activity_timing_drafts')._database_identity
    if connection.alias != 'default' or connection.vendor != 'postgresql':
        raise RuntimeError('Community storage requires PostgreSQL on the default alias.')
    if identity(connection) != identity(connections['enrolment']):
        raise RuntimeError('Verify Community and canonical learner storage use the same database.')
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regnamespace('\"Learner\"')")
        if cursor.fetchone()[0] is None:
            raise RuntimeError('The existing Learner schema is required before Community migration.')


class Migration(migrations.Migration):

    initial = True

    dependencies = [
    ]

    operations = [
        migrations.RunPython(verify_storage, migrations.RunPython.noop),
        migrations.CreateModel(
            name='Profile',
            fields=[
                ('learner_id', models.BigIntegerField(primary_key=True, serialize=False)),
                ('display_name', models.CharField(max_length=80)),
                ('has_photo', models.BooleanField(default=False)),
                ('suspended', models.BooleanField(default=False)),
            ],
            options={'db_table': '"Learner"."studio_community_profile"'},
        ),
        migrations.CreateModel(
            name='Community',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('programme_id', models.CharField(max_length=255)),
                ('cohort_id', models.CharField(max_length=128)),
                ('group_id', models.CharField(max_length=128)),
            ],
            options={
                'db_table': '"Learner"."studio_community_community"',
                'constraints': [models.UniqueConstraint(fields=('programme_id', 'cohort_id', 'group_id'), name='community_placement')],
            },
        ),
        migrations.CreateModel(
            name='Conversation',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('kind', models.CharField(choices=[('group', 'Group'), ('private', 'Private')], max_length=8)),
                ('learner_a', models.BigIntegerField(default=0)),
                ('learner_b', models.BigIntegerField(default=0)),
                ('community', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='studio_community.community')),
            ],
            options={'db_table': '"Learner"."studio_community_conversation"'},
        ),
        migrations.CreateModel(
            name='Message',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('sender_name', models.CharField(max_length=80)),
                ('body', models.TextField(max_length=4000)),
                ('client_id', models.UUIDField()),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('hidden', models.BooleanField(default=False)),
                ('conversation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='messages', to='studio_community.conversation')),
                ('sender', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='studio_community.profile')),
            ],
            options={'db_table': '"Learner"."studio_community_message"'},
        ),
        migrations.CreateModel(
            name='Membership',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('joined_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('revoked', models.BooleanField(default=False)),
                ('community', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='studio_community.community')),
                ('profile', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='studio_community.profile')),
            ],
            options={'db_table': '"Learner"."studio_community_membership"'},
        ),
        migrations.CreateModel(
            name='ReadCursor',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('message_id', models.BigIntegerField(default=0)),
                ('conversation', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='studio_community.conversation')),
                ('profile', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='studio_community.profile')),
            ],
            options={'db_table': '"Learner"."studio_community_readcursor"'},
        ),
        migrations.CreateModel(
            name='Report',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('reason', models.CharField(max_length=500)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('resolved', models.BooleanField(default=False)),
                ('message', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='studio_community.message')),
                ('reporter', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='studio_community.profile')),
            ],
            options={'db_table': '"Learner"."studio_community_report"'},
        ),
        migrations.AddConstraint(
            model_name='conversation',
            constraint=models.UniqueConstraint(fields=('community', 'kind', 'learner_a', 'learner_b'), name='community_conversation_once'),
        ),
        migrations.AddConstraint(
            model_name='conversation',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('kind', 'group'), ('learner_a', 0), ('learner_b', 0)), models.Q(('kind', 'private'), ('learner_a__gt', 0), ('learner_b__gt', models.F('learner_a'))), _connector='OR'), name='community_conversation_shape'),
        ),
        migrations.AddIndex(
            model_name='message',
            index=models.Index(fields=['conversation', 'id'], name='community_history'),
        ),
        migrations.AddIndex(
            model_name='message',
            index=models.Index(fields=['sender', 'created_at'], name='community_send_rate'),
        ),
        migrations.AddConstraint(
            model_name='message',
            constraint=models.UniqueConstraint(fields=('sender', 'client_id'), name='community_send_once'),
        ),
        migrations.AddConstraint(
            model_name='membership',
            constraint=models.UniqueConstraint(fields=('community', 'profile'), name='community_member_once'),
        ),
        migrations.AddConstraint(
            model_name='readcursor',
            constraint=models.UniqueConstraint(fields=('conversation', 'profile'), name='community_read_once'),
        ),
        migrations.AddConstraint(
            model_name='report',
            constraint=models.UniqueConstraint(fields=('message', 'reporter'), name='community_report_once'),
        ),
    ]
