"""Retire saved foreign country selections without changing other policy fields."""
from django.db import migrations


POLICY_TABLES = ('cohorts', 'modules', 'learning_courses', 'free_authoring_modules')


def use_england_calendars(apps, schema_editor):
    db = schema_editor.connection
    changed = {}
    with db.cursor() as cursor:
        if db.vendor == 'postgresql':
            cursor.execute('''SELECT c.table_name FROM information_schema.columns c
                JOIN information_schema.tables t
                  ON t.table_schema=c.table_schema AND t.table_name=c.table_name
                WHERE c.table_schema='curriculum' AND c.column_name='calendar_policy'
                  AND t.table_type='BASE TABLE' ''')
            available = {row[0] for row in cursor.fetchall()}
            for table in POLICY_TABLES:
                if table not in available:
                    continue
                cursor.execute(f'''UPDATE curriculum.{db.ops.quote_name(table)}
                    SET calendar_policy=jsonb_set(calendar_policy::jsonb, '{{country}}', '"GB"'::jsonb)
                    WHERE calendar_policy IS NOT NULL
                      AND COALESCE(UPPER(calendar_policy::jsonb->>'country'), 'GB') <> 'GB' ''')
                changed[table] = cursor.rowcount
            cursor.execute("SELECT to_regclass('curriculum.country_holiday_calendars')")
            if cursor.fetchone()[0] is not None:
                cursor.execute("DELETE FROM curriculum.country_holiday_calendars WHERE UPPER(country) <> 'GB'")
                changed['country_holiday_calendars'] = cursor.rowcount
            if any(changed.values()):
                cursor.execute("SELECT to_regclass('curriculum.cache_epoch')")
                if cursor.fetchone()[0] is not None:
                    # A global-only bump also retires programme-scoped entries.
                    cursor.execute('UPDATE curriculum.cache_epoch SET epoch=epoch+1 WHERE id=1')
        else:
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            available = {row[0] for row in cursor.fetchall()}
            for table in POLICY_TABLES:
                if table not in available:
                    continue
                quoted = db.ops.quote_name(table)
                cursor.execute(f'PRAGMA table_info({quoted})')
                if 'calendar_policy' not in {row[1] for row in cursor.fetchall()}:
                    continue
                cursor.execute(f'''UPDATE {quoted}
                    SET calendar_policy=json_set(calendar_policy, '$.country', 'GB')
                    WHERE calendar_policy IS NOT NULL
                      AND COALESCE(UPPER(json_extract(calendar_policy, '$.country')), 'GB') <> 'GB' ''')
                changed[table] = cursor.rowcount
            if 'country_holiday_calendars' in available:
                cursor.execute("DELETE FROM country_holiday_calendars WHERE UPPER(country) <> 'GB'")
                changed['country_holiday_calendars'] = cursor.rowcount
    return changed


class Migration(migrations.Migration):
    dependencies = [('curriculum_api', '0091_module_week_boundary_mode')]
    operations = [migrations.RunPython(use_england_calendars, migrations.RunPython.noop)]
