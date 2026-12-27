import uuid

import django.db.models.deletion
from django.db import migrations, models


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return  # The isolated SQLite runner provisions the unmanaged models directly.
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Feedback QR submissions require the canonical PostgreSQL database.')
    schema_editor.execute('''
        CREATE TABLE IF NOT EXISTS "Feedback".feedback_qr_publications (
            form_type varchar(40) PRIMARY KEY,
            form_id bigint NOT NULL REFERENCES "Feedback".feedback_forms(id) ON DELETE CASCADE,
            revision uuid NOT NULL,
            layout jsonb NOT NULL
        );
        CREATE TABLE IF NOT EXISTS "Feedback".feedback_qr_responses (
            id uuid PRIMARY KEY,
            form_type varchar(40) NOT NULL,
            email varchar(320) NOT NULL,
            layout jsonb NOT NULL,
            answers jsonb NOT NULL,
            submitted_at timestamptz NOT NULL
        );
        CREATE INDEX IF NOT EXISTS feedback_qr_responses_submitted
            ON "Feedback".feedback_qr_responses (submitted_at DESC, id DESC);
        REVOKE ALL ON "Feedback".feedback_qr_publications, "Feedback".feedback_qr_responses FROM PUBLIC;
    ''', params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0020_feedback_assignment_notices')]
    operations = [
        migrations.CreateModel(name='FeedbackQrPublication', fields=[
            ('form_type', models.CharField(max_length=40, primary_key=True, serialize=False)),
            ('form', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='engagement_api.feedbackform')),
            ('revision', models.UUIDField(default=uuid.uuid4)),
            ('layout', models.JSONField()),
        ], options={'db_table': 'Feedback"."feedback_qr_publications', 'managed': False}),
        migrations.CreateModel(name='FeedbackQrResponse', fields=[
            ('id', models.UUIDField(primary_key=True, editable=False, serialize=False)),
            ('form_type', models.CharField(max_length=40)),
            ('email', models.EmailField(max_length=320)),
            ('layout', models.JSONField()),
            ('answers', models.JSONField()),
            ('submitted_at', models.DateTimeField(auto_now_add=True)),
        ], options={'db_table': 'Feedback"."feedback_qr_responses', 'managed': False}),
        migrations.RunPython(install, migrations.RunPython.noop),
    ]
