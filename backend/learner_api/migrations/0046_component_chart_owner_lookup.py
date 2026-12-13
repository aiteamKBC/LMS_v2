"""Keep component saves from scanning the progress ledger for chart owners."""
import importlib

from django.db import migrations


chart = importlib.import_module('learner_api.migrations.0041_coach_chart_input_cache')
COMPONENT_EVENT = next(i for i, spec in enumerate(chart.SPECS)
                       if spec[:2] == ('curriculum', 'components'))
OWNERS = '''SELECT p.learner_id FROM changed c
    JOIN "Learner".learner_progress_entries p ON p.component_ref=c.row->>'id'
    UNION SELECT p.learner_id FROM changed c
    JOIN "Learner".learner_progress_entries p ON p.curriculum_component_ref=c.row->>'id'
    UNION SELECT r.learner_profile_id FROM changed c
    JOIN curriculum.live_session_learner_attendance r
      ON r.module_catalogue_id=c.row->>'module_catalogue_id' '''


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        # Both equality lookups need an index; an OR join can otherwise scan
        # the entire progress ledger for each changed component.
        cursor.execute('''CREATE INDEX IF NOT EXISTS chart_owner_component_ref_idx
            ON "Learner".learner_progress_entries (component_ref)
            INCLUDE (learner_id) WHERE component_ref IS NOT NULL''')
        cursor.execute('''CREATE INDEX IF NOT EXISTS chart_owner_curriculum_component_ref_idx
            ON "Learner".learner_progress_entries (curriculum_component_ref)
            INCLUDE (learner_id) WHERE curriculum_component_ref IS NOT NULL''')
        cursor.execute('''CREATE INDEX IF NOT EXISTS chart_owner_attendance_module_idx
            ON curriculum.live_session_learner_attendance (module_catalogue_id)
            INCLUDE (learner_profile_id) WHERE module_catalogue_id IS NOT NULL''')
        # Retain full-row comparisons, both old/new owners, statement-level
        # triggers and the existing transactional invalidator.
        cursor.execute(chart.definition(COMPONENT_EVENT, OWNERS))


def uninstall(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(chart.definition(COMPONENT_EVENT, chart.SPECS[COMPONENT_EVENT][2]))
        for schema, name in [('Learner', 'chart_owner_component_ref_idx'),
                             ('Learner', 'chart_owner_curriculum_component_ref_idx'),
                             ('curriculum', 'chart_owner_attendance_module_idx')]:
            cursor.execute(f'DROP INDEX IF EXISTS "{schema}".{name}')


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0045_free_course_credit_reporting'),
                    ('learner_api', '0041_coach_chart_input_cache')]
    operations = [migrations.RunPython(install, uninstall, hints={'learner_schema_migration': True})]
