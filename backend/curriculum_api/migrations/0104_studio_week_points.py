"""Optional Studio presentation configuration; never seeds curriculum or plans."""
from pathlib import Path
from django.db import migrations, models


def forwards(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Studio week Points require PostgreSQL.')
    schema_editor.execute(Path(__file__).resolve().parents[1].joinpath(
        'studio_week_points.sql').read_text(encoding='utf8'))


def backwards(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute('LOCK TABLE curriculum.studio_week_points IN ACCESS EXCLUSIVE MODE')
        cursor.execute('SELECT count(*) FROM curriculum.studio_week_points')
        if cursor.fetchone()[0]:
            raise RuntimeError('Preserve Studio configuration: explicitly reconcile its rows before reversing this migration.')
        cursor.execute('DROP TABLE curriculum.studio_week_points')


class Migration(migrations.Migration):
    atomic = True
    dependencies = [
        ('curriculum_api', '0103_retire_replaced_calendar_detail_state'),
        ('curriculum_api', '0102_coach_workspace_identity'),
    ]
    operations = [migrations.SeparateDatabaseAndState(
        database_operations=[migrations.RunPython(forwards, backwards)],
        state_operations=[migrations.CreateModel(name='StudioWeekPoints', fields=[
            ('week_id', models.TextField(primary_key=True, serialize=False)),
            ('module_id', models.TextField()),
            ('points_json', models.JSONField()),
            ('revision', models.IntegerField()),
            ('updated_by', models.BigIntegerField()),
            ('updated_at', models.DateTimeField()),
        ], options={'managed': False, 'db_table': 'curriculum"."studio_week_points'})],
    )]
