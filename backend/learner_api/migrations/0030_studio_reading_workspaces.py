"""Versioned, account-owned reading notebooks; existing learner records are untouched."""
from importlib import import_module

from django.db import connections, migrations


SQL = '''CREATE TABLE "Learner".reading_workspaces (
    account_id bigint NOT NULL REFERENCES login."Login_accounts"(id) ON DELETE CASCADE,
    component_ref varchar(100) NOT NULL,
    document_version varchar(64) NOT NULL CHECK (document_version ~ '^[a-f0-9]{64}$'),
    preferences jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(preferences) = 'object'),
    notes jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(notes) = 'array'),
    revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, component_ref, document_version)
)'''


def install(apps, schema_editor):
    connection = schema_editor.connection
    identity = import_module('learner_api.migrations.0024_activity_timing_drafts')._database_identity
    if connection.vendor != 'postgresql' or connection.alias != 'default':
        raise RuntimeError('Studio notebooks require PostgreSQL on the default migration alias.')
    if identity(connection) != identity(connections['enrolment']):
        raise RuntimeError('Verify the notebook and enrolment databases match before migrating.')
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('\"Learner\".reading_workspaces')")
        if cursor.fetchone()[0] is not None:
            raise RuntimeError('Existing notebooks require schema/history reconciliation; no DDL performed.')
    schema_editor.execute("SET LOCAL lock_timeout = '5s'")
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0029_assignment_booking_exemptions')]
    # Intentionally irreversible: a code rollback must not delete learner notes.
    operations = [migrations.RunPython(install, hints={'learner_schema_migration': True})]
