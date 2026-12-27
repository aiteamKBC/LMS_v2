"""The start-up migration report logs pending migrations without touching the schema."""
from io import StringIO
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.test import SimpleTestCase

MODULE = 'curriculum_api.management.commands.report_pending_migrations'


def migration(app, name):
    return SimpleNamespace(app_label=app, name=name)


class ReportPendingMigrationsTests(SimpleTestCase):
    def run_command(self, plan=None, error=None):
        executor = MagicMock()
        if error:
            executor.migration_plan.side_effect = error
        else:
            executor.migration_plan.return_value = plan
        out = StringIO()
        with patch(MODULE + '.MigrationExecutor', return_value=executor), \
                patch(MODULE + '.connections') as conns:
            call_command('report_pending_migrations', stdout=out)
        executor.migrate.assert_not_called()  # read-only: never applies anything
        conns.close_all.assert_called_once()
        return out.getvalue().strip()

    def test_lists_pending_migrations_on_one_line(self):
        line = self.run_command([(migration('engagement_api', '0017_attendee_feedback'), False),
                                 (migration('engagement_api', '0018_attendee_email_settings'), False)])
        tag, payload = line.split(' ', 1)
        self.assertEqual(tag, 'PENDING_MIGRATIONS')
        self.assertEqual(json.loads(payload), {
            'count': 2, 'migrations': ['engagement_api.0017_attendee_feedback',
                                       'engagement_api.0018_attendee_email_settings']})

    def test_up_to_date(self):
        self.assertEqual(self.run_command([]), 'MIGRATIONS_UP_TO_DATE')

    def test_database_error_is_reported_not_raised(self):
        line = self.run_command(error=RuntimeError('db down'))
        self.assertEqual(line, 'MIGRATION_CHECK_FAILED {"error": "RuntimeError"}')
