"""Move Coach profile/account links and workspace grants to the Coach table."""
from pathlib import Path
from django.db import migrations


def forwards(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Coach workspace identity requires PostgreSQL.')
    schema_editor.execute(Path(__file__).resolve().parents[1].joinpath(
        'coach_workspace_identity.sql').read_text(encoding='utf-8'))


class Migration(migrations.Migration):
    dependencies = [('curriculum_api', '0101_module_hours_workflows')]
    # Keep transferred identities/history when rolling application code back.
    operations = [migrations.RunPython(forwards)]
