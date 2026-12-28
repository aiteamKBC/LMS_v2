"""Allow a specific enrolment to submit a specific assignment without an MCM."""
from importlib import import_module

from django.db import connections, migrations


SQL = '''
CREATE TABLE "Learner".assignment_booking_exemptions (
    enrolment_id integer NOT NULL REFERENCES enrolment."Created_users"(id) ON DELETE CASCADE,
    component_id text NOT NULL,
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    granted_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (enrolment_id, component_id)
);
'''


def install(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != 'postgresql':
        return
    identity = import_module('learner_api.migrations.0024_activity_timing_drafts')._database_identity
    if connection.alias != 'default' or identity(connection) != identity(connections['enrolment']):
        raise RuntimeError('Verify the assignment and enrolment databases match before installing exemptions.')
    schema_editor.execute("SET LOCAL lock_timeout = '5s'")
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0028_attendance_mode_history')]
    operations = [migrations.RunPython(install, hints={'learner_schema_migration': True})]
