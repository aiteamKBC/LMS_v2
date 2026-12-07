"""Retire model state for storage already absent from the normalized schema.

The country-calendar and normalized module projections replaced these tables.
Historical installations are never allowed to discard populated storage
silently: an operator must reconcile those rows before this migration proceeds.
"""
from django.db import migrations


TABLES = (
    '"curriculum".england_holidays',
    '"curriculum".module_authoring_advanced_details',
)


def retire_empty_replaced_tables(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        raise RuntimeError("Curriculum normalized-state retirement requires PostgreSQL.")
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        for table in TABLES:
            cursor.execute("SELECT to_regclass(%s)", [table])
            if cursor.fetchone()[0] is None:
                continue
            cursor.execute(f"SELECT count(*) FROM {table}")
            count = cursor.fetchone()[0]
            if count:
                raise RuntimeError(
                    f"Refusing to retire {table}: it contains {count} historical row(s)."
                )
            cursor.execute(f"DROP TABLE {table}")


class Migration(migrations.Migration):
    atomic = True
    dependencies = [("curriculum_api", "0102_merge_retained_country_calendars")]
    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(retire_empty_replaced_tables, migrations.RunPython.noop),
            ],
            state_operations=[
                migrations.DeleteModel("EnglandHoliday"),
                migrations.DeleteModel("ModuleAuthoringAdvancedDetails"),
            ],
        ),
    ]
