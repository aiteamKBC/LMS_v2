"""Bulk read regressions; all database/service boundaries are mocked."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from unittest.mock import patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase

from curriculum_api.attendance.infrastructure import recorded_outcomes as reporting


class BulkAttendanceCorrectionTests(SimpleTestCase):
    def setUp(self):
        self.records = [{'recordKey': 'live:1', 'learnerId': '101', 'attendance': 'absent'},
                        {'recordKey': 'live:2', 'learnerId': '102', 'attendance': 'absent'},
                        {'recordKey': 'live:3', 'learnerId': '101', 'attendance': 'absent'}]
        self.contexts = {
            'live:1': {'learner_profile_id': 7, 'source_id': 'O1'},
            'live:2': {'learner_profile_id': 8, 'source_id': 'O1'},
            'live:3': {'learner_profile_id': 7, 'source_id': 'O1:M2'},
        }
        self.correction = {'learner_id': 7, 'source_id': 'O1', 'status': 'present', 'is_deleted': False}
        self.context_query = self.enterContext(patch.object(reporting, 'register_context', return_value=self.contexts))
        self.query = self.enterContext(patch('coach_api.models.CoachAttendanceSourceAdjustment.objects.filter'))
        self.query.return_value.values.return_value = [self.correction]
        self.recordings = self.enterContext(patch.object(reporting, 'recorded_sources', return_value={}))

    def test_manual_presence_reaches_bulk_without_changing_saved_evidence(self):
        original = deepcopy(self.records)
        result = reporting.apply_recorded_outcomes(self.records)
        self.assertEqual(result[0]['attendance'], 'present')
        self.assertNotIn('effectiveAttendance', result[0])
        self.assertNotIn('attendanceBasis', result[0])
        self.assertEqual(self.records, original)
        self.assertEqual(result[1:], original[1:])
        self.query.assert_called_once_with(learner_id__in={7, 8}, source='microsoft-teams',
                                           source_id__in={'O1', 'O1:M2'})

    def test_manual_absence_overrides_present_and_recorded_outcomes(self):
        self.correction['status'] = 'absent'
        self.records[0].update(attendance='present', effectiveAttendance='present', attendanceBasis='recorded')
        result = reporting.apply_recorded_outcomes(self.records[:1])
        self.assertEqual(result[0]['attendance'], 'absent')
        self.assertNotIn('effectiveAttendance', result[0])
        self.assertNotIn('attendanceBasis', result[0])
        self.recordings.assert_not_called()

    def test_reset_uses_underlying_saved_status(self):
        self.correction['status'] = ''
        self.assertEqual(reporting.apply_recorded_outcomes(self.records), self.records)

    def test_deleted_correction_excludes_only_its_learner_and_module(self):
        self.correction['is_deleted'] = True
        self.assertEqual(reporting.apply_recorded_outcomes(self.records), self.records[1:])

    def test_shared_module_correction_does_not_change_owner_module(self):
        self.correction['source_id'] = 'O1:M2'
        result = reporting.apply_recorded_outcomes(self.records)
        self.assertEqual([row['attendance'] for row in result], ['absent', 'absent', 'present'])

    def test_missing_or_unrelated_correction_preserves_the_register(self):
        self.correction['learner_id'] = 99
        self.assertEqual(reporting.apply_recorded_outcomes(self.records), self.records)

    def test_kbc_record_is_not_changed_by_matching_key_in_other_source(self):
        self.records.append({'recordKey': 'kbc:1', 'learnerId': '101', 'attendance': 'absent'})
        self.assertEqual(reporting.apply_recorded_outcomes(self.records)[-1], self.records[-1])

    def test_unavailable_corrections_are_not_silently_reported_as_success(self):
        self.query.side_effect = DatabaseError('unavailable')
        with self.assertRaises(DatabaseError):
            reporting.apply_recorded_outcomes(self.records)

    def test_empty_input_needs_no_correction_lookup(self):
        self.context_query.return_value = {}
        self.assertEqual(reporting.apply_recorded_outcomes([]), [])
        self.query.assert_not_called()

    def test_register_context_scopes_replaced_modules_like_correction_writer(self):
        with patch.object(reporting.LiveSessionLearnerAttendance.objects, 'filter') as rows, \
                patch.object(reporting.LiveSession.objects, 'filter') as sessions:
            rows.return_value.values.return_value = [
                {'id': 1, 'learner_profile_id': 7, 'occurrence_id': 'O1', 'live_session_id': 'S1', 'module_catalogue_id': 'M1'},
                {'id': 3, 'learner_profile_id': 7, 'occurrence_id': 'O1', 'live_session_id': 'S1', 'module_catalogue_id': 'M2'},
            ]
            sessions.return_value.values_list.return_value = [('S1', 'M1')]
            contexts = REAL_REGISTER_CONTEXT(self.records)
        self.assertEqual(contexts['live:1']['source_id'], 'O1')
        self.assertEqual(contexts['live:3']['source_id'], 'O1:M2')

    def test_history_and_recent_reads_use_the_corrected_outcome(self):
        from curriculum_api.attendance.api.history import _with_warnings

        for payload in ({'records': self.records}, {'recent': {'101': [self.records[0]], '102': [self.records[1]]}}):
            with self.subTest(payload=next(iter(payload))):
                response = _with_warnings(payload, None)
                data = json.loads(response.content)
                rows = data['records'] if 'records' in data else data['recent']['101']
                self.assertEqual(rows[0]['attendance'], 'present')
                self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_day_and_month_reads_use_the_corrected_outcome(self):
        from curriculum_api.attendance.api import live_register as views
        from curriculum_api.attendance.infrastructure import live_register_reads as reader

        rows_by_model = {
            'LiveSession': [{'id': 'S1', 'module_catalogue_id': 'M1', 'module_title': 'Example module', 'repeat_pattern': 'weekly'}],
            'LiveSessionOccurrence': [{'id': 'O1', 'live_session_id': 'S1', 'session_number': 1,
                                      'scheduled_start': datetime(2026, 11, 10, 10, tzinfo=timezone.utc),
                                      'scheduled_end': datetime(2026, 11, 10, 12, tzinfo=timezone.utc)}],
            'LiveSessionLearnerAttendance': [{'id': 1, 'occurrence_id': 'O1', 'module_catalogue_id': 'M1',
                                              'learner_profile_id': 7, 'attendance_status': 'absent'}],
        }
        for model, rows in rows_by_model.items():
            manager = self.enterContext(patch.object(getattr(reader, model), 'objects'))
            query = manager.using.return_value.filter.return_value
            query.filter.return_value = query
            query.exclude.return_value = query
            query.values.return_value = rows
        self.enterContext(patch.object(reader, 'aptem_ids_by_profile', return_value={7: '101'}))
        self.enterContext(patch.object(reader, 'saved_parallel_links', return_value=({}, {})))
        factory = RequestFactory()
        for endpoint, params in (
            (views.bulk_attendance_live_day_records, {'date': '2026-11-10'}),
            (views.bulk_attendance_live_month_records, {'month': '2026-11'}),
        ):
            with self.subTest(endpoint=endpoint.__name__):
                response = endpoint(factory.get('/', {**params, 'module_catalogue_id': 'M1'}))
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(json.loads(response.content)['records'][0]['attendance'], 'present')

    def test_uncorrected_lazy_record_still_receives_recording_credit(self):
        from types import SimpleNamespace

        self.query.return_value.values.return_value = []
        self.recordings.return_value = {'101': SimpleNamespace(id=17)}
        self.records[0].update(occurrenceId='O1', sessionDate='2026-11-10', source='live')
        with patch.object(reporting, 'manual_corrections', return_value=set()), \
                patch.object(reporting.LiveSessionOccurrence.objects, 'filter') as occurrences, \
                patch.object(reporting, 'apply_recorded_attendance') as recordings:
            occurrences.return_value.values.return_value = []
            recordings.side_effect = lambda rows, source, mode: [{**row, 'attendance_basis': 'recorded'} for row in rows]
            result = reporting.apply_recorded_outcomes(self.records[:1])
        self.assertEqual(result[0]['attendance'], 'absent')
        self.assertEqual(result[0]['effectiveAttendance'], 'present')
        self.assertEqual(result[0]['attendanceBasis'], 'recorded')


REAL_REGISTER_CONTEXT = reporting.register_context
