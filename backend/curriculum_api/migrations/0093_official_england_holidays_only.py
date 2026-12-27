"""Keep historical closures intact; active readers enforce official holidays.

The earlier destructive data rewrite is intentionally retired. Keep this graph
node for databases that already recorded it, without rewriting any saved policy,
cache, session override or historical closure on databases where it is pending.
Previously changed records require a separately scoped recovery from evidence.
"""
from django.db import migrations


def retire_manual_holidays(apps, schema_editor):
    return {}


class Migration(migrations.Migration):
    dependencies = [('curriculum_api', '0092_england_only_holiday_calendars')]
    operations = [migrations.RunPython(retire_manual_holidays, migrations.RunPython.noop)]
