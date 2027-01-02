"""Execute the reader's attendance predicate against isolated synthetic rows."""
import sqlite3
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import live_session_progress as live


class CatalogueParallelCompletionTests(SimpleTestCase):
    def setUp(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = []
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        source = SimpleNamespace(id=7, _case_file_profile=SimpleNamespace(pk=70, enrolment_id=7))
        with patch.object(live, 'connections', {'enrolment': connection}), \
             patch.object(live, 'read_manual_live_credits', return_value=({}, [])):
            live.read_catalogue_live_credits(source, [dict(componentId='C', moduleId='M', type='live_session')])
        sql = cursor.execute.call_args.args[0]
        self.predicate = sql[sql.index("r.attendance_status='present'"):sql.index('AND o.scheduled_end<=')]
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_function('btrim', 1, lambda value: value.strip() if value is not None else None)

    def qualifies(self, **changes):
        values = dict(attendance_status='present', attended_seconds=0, attendance_report_id=None,
                      attendance_basis='parallel', parallel_source_occurrence_id='GUEST',
                      parallel_source_module_id='OTHER')
        values.update(changes)
        row = ','.join(f'? AS {field}' for field in values)
        return bool(self.db.execute(f'''SELECT 1 FROM (SELECT {row}) r
            CROSS JOIN (SELECT 'REPORT' AS attendance_report_id) o WHERE {self.predicate}''',
            list(values.values())).fetchone())

    def test_resolved_parallel_credit_does_not_require_original_provider_seconds_or_report(self):
        for seconds in (0, 4, 180):
            with self.subTest(seconds=seconds):
                self.assertTrue(self.qualifies(attended_seconds=seconds))

    def test_absent_unmarked_and_revoked_parallel_credit_remain_ineligible(self):
        for changes in (dict(attendance_status='absent'), dict(attendance_status='unmarked'),
                        dict(parallel_source_occurrence_id=None), dict(parallel_source_module_id=None),
                        dict(parallel_source_occurrence_id='  '), dict(parallel_source_module_id=''),
                        dict(attendance_basis='teams'), dict(attendance_basis='recorded')):
            with self.subTest(changes=changes):
                self.assertFalse(self.qualifies(**changes))

    def test_ordinary_provider_threshold_and_report_identity_are_unchanged(self):
        for seconds, report, expected in ((180, 'REPORT', False), (181, 'REPORT', True),
                                          (7200, 'OLD', False), (7200, None, False)):
            with self.subTest(seconds=seconds, report=report):
                self.assertEqual(self.qualifies(attendance_basis='teams', attended_seconds=seconds,
                                               attendance_report_id=report), expected)

    def test_parallel_completion_deduplicates_without_new_hours_or_ksbs(self):
        credit=dict(componentId='C',moduleId='M',title='Synthetic lecture',occurrenceId='ORIGINAL',
                    hours=2.5,verifiedSeconds=0,submittedAt='2026-10-01T12:00:00+00:00')
        record=dict(id=1,component_ref='C',module_ref='M',accepted=True,actual_seconds=9000,
                    attendance_occurrence_id='ORIGINAL',ksbs=['K1'])
        before=deepcopy(record)
        metrics={'M':{'hours':{'actual':2.5}}}
        self.assertEqual(live.supplement_module_hours(metrics,[record],[credit,credit]),metrics)
        progress=live.supplement_component_progress([],[credit,credit])
        self.assertEqual(len(progress),1)
        self.assertEqual(progress[0]['ksbs'],[])
        self.assertEqual(progress[0]['verifiedSeconds'],0)
        self.assertEqual(len(live.supplement_component_progress(progress,[credit])),1)
        self.assertEqual(record,before)
