"""Default-off visibility preference; no learner, progress or curriculum rewrite."""
from importlib import import_module
from django.db import connections, migrations

SQL = '''CREATE TABLE "Learner".presentation_settings (
    enrolment_id integer PRIMARY KEY REFERENCES enrolment."Created_users"(id) ON DELETE CASCADE,
    required_activities_only boolean NOT NULL DEFAULT false,
    updated_by bigint NOT NULL REFERENCES login."Login_accounts"(id),
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
)'''


def install(apps, schema_editor):
    connection = schema_editor.connection
    identity = import_module('learner_api.migrations.0024_activity_timing_drafts')._database_identity
    if connection.vendor != 'postgresql' or connection.alias != 'default':
        raise RuntimeError('Learner presentation settings require the verified PostgreSQL migration alias.')
    if identity(connection) != identity(connections['enrolment']):
        raise RuntimeError('Default and enrolment must identify the same database before migrating.')
    schema_editor.execute("SET LOCAL lock_timeout = '5s'")
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0030_studio_reading_workspaces')]
    # Retain saved preferences on code rollback; deletion needs an explicit decision.
    operations = [migrations.RunPython(install, hints={'learner_schema_migration': True})]
