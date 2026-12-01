"""Retire manual holidays from active calendars without deleting their records."""
from django.db import migrations


POLICY_TABLES = ('cohorts', 'modules', 'learning_courses', 'free_authoring_modules')


def retire_manual_holidays(apps, schema_editor):
    db = schema_editor.connection
    changed = {}
    with db.cursor() as cursor:
        if db.vendor == 'postgresql':
            cursor.execute('''SELECT c.table_name, c.column_name
                FROM information_schema.columns c JOIN information_schema.tables t
                  ON t.table_schema=c.table_schema AND t.table_name=c.table_name
                WHERE c.table_schema='curriculum' AND t.table_type='BASE TABLE'
                  AND c.column_name IN ('calendar_policy', 'session_holidays', 'is_archived')''')
            columns = set(cursor.fetchall())
            for table in POLICY_TABLES:
                quoted = f'curriculum.{db.ops.quote_name(table)}'
                if (table, 'calendar_policy') in columns:
                    cursor.execute(f'''UPDATE {quoted}
                        SET calendar_policy=jsonb_set(calendar_policy::jsonb, '{{manualHolidays}}', '[]'::jsonb)
                        WHERE jsonb_typeof(calendar_policy::jsonb->'manualHolidays')='array'
                          AND calendar_policy::jsonb->'manualHolidays'<>'[]'::jsonb''')
                    changed[table + '.manualHolidays'] = cursor.rowcount
                if (table, 'session_holidays') in columns:
                    cursor.execute(f'''UPDATE {quoted} SET session_holidays='[]'::jsonb
                        WHERE session_holidays IS NOT NULL AND session_holidays::jsonb<>'[]'::jsonb''')
                    changed[table + '.sessionHolidays'] = cursor.rowcount
            if ('holidays', 'is_archived') in columns:
                cursor.execute('UPDATE curriculum.holidays SET is_archived=TRUE WHERE is_archived IS NOT TRUE')
                changed['holidays.archived'] = cursor.rowcount
            if any(changed.values()):
                cursor.execute("SELECT to_regclass('curriculum.cache_epoch')")
                if cursor.fetchone()[0] is not None:
                    cursor.execute('UPDATE curriculum.cache_epoch SET epoch=epoch+1 WHERE id=1')
        else:
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = {row[0] for row in cursor.fetchall()}
            for table in (*POLICY_TABLES, 'holidays'):
                if table not in tables:
                    continue
                quoted = db.ops.quote_name(table)
                cursor.execute(f'PRAGMA table_info({quoted})')
                columns = {row[1] for row in cursor.fetchall()}
                if 'calendar_policy' in columns:
                    cursor.execute(f'''UPDATE {quoted}
                        SET calendar_policy=json_set(calendar_policy, '$.manualHolidays', json('[]'))
                        WHERE json_array_length(calendar_policy, '$.manualHolidays')>0''')
                    changed[table + '.manualHolidays'] = cursor.rowcount
                if 'session_holidays' in columns:
                    cursor.execute(f'''UPDATE {quoted} SET session_holidays='[]'
                        WHERE session_holidays IS NOT NULL AND session_holidays<>'[]' ''')
                    changed[table + '.sessionHolidays'] = cursor.rowcount
                if table == 'holidays' and 'is_archived' in columns:
                    cursor.execute('UPDATE holidays SET is_archived=1 WHERE is_archived IS NOT 1')
                    changed['holidays.archived'] = cursor.rowcount
    return changed


class Migration(migrations.Migration):
    dependencies = [('curriculum_api', '0092_england_only_holiday_calendars')]
    operations = [migrations.RunPython(retire_manual_holidays, migrations.RunPython.noop)]
