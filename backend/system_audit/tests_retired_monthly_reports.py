"""Historical monthly-report revisions survive without a live source table."""

from django.test import SimpleTestCase

from curriculum_api import versioning
from system_audit.writes import ENTITY_LABELS, WORKSPACE_BY_ENTITY


class RetiredMonthlyReportAuditTests(SimpleTestCase):
    def test_monthly_report_history_has_metadata_but_no_ingestion_table(self):
        self.assertNotIn('learner_monthly_reports', versioning.VERSIONED_TABLES)
        self.assertIn('monthly_report', versioning.ENTITY_TYPES)
        self.assertEqual(WORKSPACE_BY_ENTITY['monthly_report'], 'learner')
        self.assertEqual(ENTITY_LABELS['monthly_report'], ('Monthly report', '/learner/monthly-logs'))
        self.assertIn('learned_summary', versioning.SNAPSHOT_COLUMNS['monthly_report'])
