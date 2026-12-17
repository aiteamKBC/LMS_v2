"""Exercise the schedule module SELECT against the normalized module schema."""
import sqlite3
from datetime import date, timedelta
from unittest.mock import patch

from django.test import SimpleTestCase

from .builder_activity_dates import read_builder_activity_dates, STUDY_WEEK_SCHEDULE_SQL


def project_weeks(_module, _group, weeks):
    start = date(2026, 10, 5)
    for offset, week in enumerate(weeks):
        week_start = start + timedelta(days=offset * 7)
        week['studyWeekStartDate'] = week_start.isoformat()
        week['studyWeekEndDate'] = (week_start + timedelta(days=6)).isoformat()
    return weeks


class BuilderActivitySchemaTests(SimpleTestCase):
    def test_optional_week_count_uses_schema_tolerant_json_access(self):
        self.assertNotIn('weeks_number', STUDY_WEEK_SCHEDULE_SQL)
        self.assertNotIn('session_holidays', STUDY_WEEK_SCHEDULE_SQL)
        self.assertIn('m.week_boundary_mode', STUDY_WEEK_SCHEDULE_SQL)

    def test_assignment_dates_load_without_module_deletion_columns(self):
        with sqlite3.connect(':memory:') as db:
            db.execute("ATTACH DATABASE ':memory:' AS curriculum")
            db.executescript('''
                CREATE TABLE curriculum.modules (module_catalogue_id TEXT, start_date TEXT,
                    sessions_number INTEGER, session_week_day TEXT, session_start_time TEXT,
                    session_end_time TEXT, cohort_id TEXT, session_overrides TEXT);
                INSERT INTO curriculum.modules VALUES
                    ('M1', '2026-10-05', 1, 'Monday', '10:00', '11:00', 'C1', '{}'),
                    ('M2', '2026-11-02', 1, 'Monday', '10:00', '11:00', 'C2', '{}');
            ''')
            module_rows = []

            class Cursor:
                def execute(self, sql, params):
                    if 'FROM curriculum.modules' in sql:
                        # Only the Postgres JSON accessor and array binding need
                        # translation; the actual selected columns remain intact.
                        sql = sql.replace("to_jsonb(m)->'session_overrides'", 'session_overrides')
                        sql = sql.replace(STUDY_WEEK_SCHEDULE_SQL, "'{}'")
                        sql = sql.replace('=ANY(%s)', ' IN (' + ','.join('?' for _ in params[0]) + ')')
                        self.result = db.execute(sql, params[0]).fetchall()
                        module_rows.extend(self.result)
                    elif 'FROM curriculum.weeks' in sql:
                        self.result = [('W1', 'M1', 'Week 1')]
                    else:
                        raise AssertionError('Unexpected query')

                def fetchall(self):
                    return self.result

            with patch('curriculum_api.views.cohort_selected_holidays_by_cohort', return_value={'C1': []}), \
                    patch('learner_api.weekly_calendar.prepare_weekly_calendars',
                          side_effect=lambda rows: list(rows)), \
                    patch('curriculum_api.delivery_calendar.project_module_session_plan_to_weeks',
                          side_effect=project_weeks):
                result = read_builder_activity_dates(Cursor(), ['M1'], components=[
                    ('A1', 'M1', 'W1', 'Assignment', 'assignment', {'dueTiming': 'end of week'}),
                    ('A2', 'M2', 'W2', 'Other assignment', 'assignment', {}),
                ])
            self.assertEqual([row[0] for row in module_rows], ['M1'])
            self.assertEqual(set(result), {'A1'})
            self.assertEqual(result['A1']['date'], '2026-10-05')
            self.assertEqual(result['A1']['due_timing'], 'end of week')

            # Exercise the direct SQL path, including an empty legacy week.
            db.execute("UPDATE curriculum.modules SET start_date=NULL")

            class HeadingCursor(Cursor):
                def execute(self, sql, params):
                    super().execute(sql, params)
                    if 'FROM curriculum.weeks' in sql:
                        self.result = [('W1', 'M1', 'Lecture 16/12/2026'),
                                       ('W2', 'M2', 'Lecture 16/12/2026')]

            def calendars(rows):
                return [dict(row, source_type='mba-legacy' if row['module_catalogue_id'] == 'M2'
                             else 'module_authoring') for row in rows]

            windows = {}
            with patch('curriculum_api.delivery_calendar.read_module_calendar_context', side_effect=calendars), \
                    patch('curriculum_api.delivery_calendar.project_module_session_plan_to_weeks'):
                read_builder_activity_dates(HeadingCursor(), ['M1', 'M2'], components=[], week_windows=windows)
            self.assertIsNone(windows['M1', 'W1']['start'])
            self.assertEqual(windows['M2', 'W2']['start'], '2026-12-16')
