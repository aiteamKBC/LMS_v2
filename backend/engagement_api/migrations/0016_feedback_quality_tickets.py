"""Durable future-submission automation and general Quality ticket records."""
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return  # The isolated runner explicitly provisions an in-memory model.
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Quality automation requires the canonical PostgreSQL default database.')
    schema_editor.execute('''
        SET LOCAL lock_timeout = '5s';
        SET LOCAL statement_timeout = '30s';
        DO $$ BEGIN
            IF to_regclass('"Feedback".quality_tickets') IS NOT NULL
               AND obj_description(to_regclass('"Feedback".quality_tickets'),'pg_class')
                   IS DISTINCT FROM 'LMS feedback Quality ticket automation v1' THEN
                RAISE EXCEPTION 'An unrecognized Feedback quality_tickets table already exists';
            END IF;
        END; $$;
        CREATE TABLE IF NOT EXISTS "Feedback".quality_tickets (
            response_id bigint PRIMARY KEY REFERENCES "Feedback".feedback_responses(id) ON DELETE RESTRICT,
            ticket_id uuid NOT NULL UNIQUE,
            state varchar(20) NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','synced','failed','not_required')),
            attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            error text NOT NULL DEFAULT '',
            ticket_data jsonb NOT NULL DEFAULT '{}'::jsonb,
            requested_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            next_attempt_at timestamptz NOT NULL DEFAULT now()
        );
        COMMENT ON TABLE "Feedback".quality_tickets IS 'LMS feedback Quality ticket automation v1';
        CREATE INDEX IF NOT EXISTS feedback_quality_tickets_pending_idx
            ON "Feedback".quality_tickets (next_attempt_at,response_id) WHERE state IN ('pending','failed');
        REVOKE ALL ON "Feedback".quality_tickets FROM PUBLIC;
    ''', params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0015_review_feedback_outbox')]
    operations = [
        migrations.CreateModel(
            name='FeedbackQualityTicket',
            fields=[
                ('response', models.OneToOneField(db_column='response_id', on_delete=django.db.models.deletion.PROTECT,
                    primary_key=True, related_name='quality_ticket_job', serialize=False, to='engagement_api.feedbackresponse')),
                ('ticket_id', models.UUIDField(unique=True)),
                ('state', models.CharField(default='pending', max_length=20)),
                ('attempts', models.PositiveIntegerField(default=0)),
                ('error', models.TextField(blank=True, default='')),
                ('ticket_data', models.JSONField(default=dict)),
                ('requested_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('next_attempt_at', models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={'db_table': 'Feedback"."quality_tickets', 'managed': False},
        ),
        migrations.RunPython(install, reverse_code=migrations.RunPython.noop),
    ]
