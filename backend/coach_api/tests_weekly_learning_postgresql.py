"""Execute ST-04's authored week metadata SELECT on disposable PostgreSQL."""
from unittest import skipUnless

from django.db import connections
from django.test import TransactionTestCase

class MetadataCursor:
    def __init__(self, real_cursor):
        self.real_cursor = real_cursor
        self.metadata_rows = []
        self.executed_metadata_query = False

    def execute(self, sql, params=None):
        normalized = ' '.join(str(sql).split())
        if normalized.startswith('SELECT id,module_catalogue_id,week_number,title,summary,learning_outcomes,'):
            self.real_cursor.execute(sql, params)
            columns = [column.name for column in self.real_cursor.description]
            self.metadata_rows = [dict(zip(columns, row)) for row in self.real_cursor.fetchall()]
            self.executed_metadata_query = True


@skipUnless(connections['enrolment'].vendor == 'postgresql', 'Requires disposable PostgreSQL')
class WeeklyMetadataPostgreSQLTests(TransactionTestCase):
    databases = {'default', 'enrolment'}

    def test_existing_week_metadata_projection_executes_on_isolated_postgresql(self):
        # Import inside the test so Django's loader does not rediscover the
        # existing TestCase through this integration-test module.
        from .tests_weekly_learning import WeeklyLearningTests

        config = connections['enrolment'].settings_dict
        self.assertIn((config.get('HOST') or '').lower(), {'127.0.0.1', 'localhost'})
        self.assertTrue((config.get('NAME') or '').startswith('test_'))

        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''INSERT INTO curriculum.weeks
                (id,module_catalogue_id,week_number,title,summary,learning_outcomes,display_order,
                 holiday_note_enabled,holiday_note,status)
                VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,false,'','active')''',
                ['W1', 'M1', 1, 'PostgreSQL week', 'PostgreSQL introduction',
                 '["PostgreSQL outcome"]', 1])
            probe = MetadataCursor(cursor)
            payload, _, _ = WeeklyLearningTests().projection(
                week_metadata=True,
                execution_cursor=probe,
                real_week_metadata=True,
            )

        self.assertTrue(probe.executed_metadata_query)
        self.assertEqual(probe.metadata_rows, [{
            'id': 'W1',
            'module_catalogue_id': 'M1',
            'week_number': 1,
            'title': 'PostgreSQL week',
            'summary': 'PostgreSQL introduction',
            'learning_outcomes': '["PostgreSQL outcome"]',
            'holiday_note_enabled': False,
            'holiday_note': '',
            'display_order': 1,
        }])
        self.assertEqual(payload['selectedWeek']['introduction'], 'PostgreSQL introduction')
        self.assertEqual(payload['selectedWeek']['learningOutcomes'], ['PostgreSQL outcome'])
