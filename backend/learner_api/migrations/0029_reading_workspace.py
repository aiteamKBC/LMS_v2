"""Add private reading state only; no learner progress/history backfill."""
from importlib import import_module

from django.db import connections, migrations


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    identity = import_module('learner_api.migrations.0024_activity_timing_drafts')._database_identity
    connection = schema_editor.connection
    if connection.alias != 'default' or identity(connection) != identity(connections['enrolment']):
        raise RuntimeError('Verify default and enrolment target the same database before installing reading notebooks.')
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute('''CREATE TABLE "Learner".reading_workspaces (
            account_id bigint NOT NULL REFERENCES login."Login_accounts"(id) ON DELETE CASCADE,
            component_ref varchar(100) NOT NULL,
            document_version varchar(64) NOT NULL CHECK (document_version ~ '^[a-f0-9]{64}$'),
            preferences jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(preferences)='object'),
            notes jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(notes)='array'),
            revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(account_id,component_ref,document_version)
        )''')


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0028_attendance_mode_history')]
    operations = [migrations.RunPython(install, migrations.RunPython.noop, hints={'learner_schema_migration': True})]
