"""Keep saved country selections and imported calendars intact.

The earlier destructive data rewrite is intentionally retired. Keep this graph
node for databases that already recorded it, without rewriting any saved policy,
cache, session override or historical closure on databases where it is pending.
Previously changed records require a separately scoped recovery from evidence.
"""
from django.db import migrations


def use_england_calendars(apps, schema_editor):
    return {}


class Migration(migrations.Migration):
    dependencies = [('curriculum_api', '0091_module_week_boundary_mode')]
    operations = [migrations.RunPython(use_england_calendars, migrations.RunPython.noop)]
