"""Recorded labels start at the saved delivery transition, without writes."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from django.utils import timezone as django_timezone

from learner_api import recorded_attendance as recorded
from learner_api.attendance_rules import attendance_outcome
from learner_api.live_attendance_reporting import AttendanceHistoryUnavailable, project_live_attendance


class RecordedAttendanceHistoryTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
        self.switch = datetime(2026, 10, 7, 12, tzinfo=timezone.utc)
        self.source = SimpleNamespace(id=123, learner_type='apprenticeship')
        self.timeline = ('live', [(self.switch, 'lazy')])
        self.enterContext(django_timezone.override('Europe/London'))
        self.mode = self.enterContext(patch.object(recorded, 'saved_delivery_mode', return_value='lazy'))
        self.history = self.enterContext(patch('learner_api.live_attendance_reporting.delivery_timeline',
                                              return_value=self.timeline))

    def row(self, key, at, status='absent', **extra):
        return {'source': 'microsoft-teams', 'session_id': key, 'occurrence_id': key,
                'attendance_status': status, 'session_date': at.date(),
                'scheduled_start': at - timedelta(hours=2), 'scheduled_end': at, **extra}

    def apply(self, rows, watched=()):
        return recorded.apply_recorded_attendance(rows, self.source, watched=set(watched), now=self.now)

    def test_two_pre_conversion_absences_stay_absent(self):
        rows = [self.row(str(day), self.switch.replace(day=day)) for day in (2, 6, 13, 20, 27)]
        rows += [self.row('visit', self.switch + timedelta(days=30), 'present')]
        original = deepcopy(rows)
        result = self.apply(rows)
        self.assertEqual([attendance_outcome(row, self.now)[0] for row in result],
                         ['absent', 'absent', 'awaiting_recording', 'awaiting_recording', 'awaiting_recording', 'present'])
        self.assertEqual(rows, original)
        self.assertEqual(result[:2], original[:2])
        self.history.assert_called_once_with(123)
        self.assertEqual(
            [attendance_outcome(row, self.now) for row in project_live_attendance(result, self.timeline, now=self.now)],
            [attendance_outcome(row, self.now) for row in project_live_attendance(original, self.timeline, now=self.now)])

    def test_watching_does_not_replace_absence_before_activation(self):
        rows = [self.row('before', self.switch - timedelta(days=1)),
                self.row('after', self.switch + timedelta(days=1))]
        result = self.apply(rows, watched={'before', 'after'})
        self.assertEqual(result[0], rows[0])
        self.assertEqual(result[1]['final_outcome'], 'recorded')
        self.assertEqual(result[1]['raw_attendance_status'], 'absent')

    def test_transition_boundary_uses_same_session_end_as_live_reporting(self):
        rows = [self.row('before', self.switch - timedelta(microseconds=1)),
                self.row('boundary', self.switch),
                self.row('ongoing-at-switch', self.switch + timedelta(hours=1))]
        result = self.apply(rows)
        self.assertEqual(result[0], rows[0])
        self.assertEqual([row['final_outcome'] for row in result[1:]], ['awaiting_recording'] * 2)

    def test_live_period_between_recorded_periods_preserves_absence(self):
        self.history.return_value = ('live', [(self.switch, 'lazy'),
            (self.switch + timedelta(days=7), 'live'), (self.switch + timedelta(days=14), 'lazy')])
        rows = [self.row(str(day), self.switch + timedelta(days=day)) for day in (1, 8, 15)]
        result = self.apply(rows)
        self.assertEqual([row.get('final_outcome', row['attendance_status']) for row in result],
                         ['awaiting_recording', 'absent', 'awaiting_recording'])

    def test_recorded_from_enrolment_retains_recorded_outcomes(self):
        self.history.return_value = ('lazy', [(self.switch, 'lazy')])
        self.assertEqual(self.apply([self.row('one', self.switch + timedelta(days=1))])[0]['final_outcome'],
                         'awaiting_recording')

    def test_pending_request_does_not_activate_recorded_mode(self):
        self.mode.return_value = 'live'
        rows = [self.row('one', self.switch + timedelta(days=1))]
        self.assertEqual(self.apply(rows), rows)
        self.history.assert_not_called()

    def test_missing_history_fails_visibly(self):
        self.history.side_effect = AttendanceHistoryUnavailable('No verified date')
        with self.assertRaises(AttendanceHistoryUnavailable):
            self.apply([self.row('one', self.switch + timedelta(days=1))])

    def test_present_future_active_cancelled_and_manual_rows_are_preserved(self):
        rows = [self.row('present', self.switch, 'present'), self.row('future', self.now + timedelta(days=1)),
                self.row('active', self.now + timedelta(hours=1)),
                self.row('cancelled', self.switch, occurrence_status='cancelled'),
                self.row('manual', self.switch, source='manual')]
        self.assertEqual(self.apply(rows), rows)
        self.history.assert_not_called()

    def test_naive_utc_instants_and_date_only_business_timezone(self):
        self.history.return_value = ('live', [(datetime(2026, 7, 1, 22, 30, tzinfo=timezone.utc), 'lazy')])
        rows = [{'source': 'kbc-attendance', 'session_id': 'day', 'attendance_status': 'absent',
                 'session_date': datetime(2026, 7, 2).date()},
                self.row('naive', datetime(2026, 7, 2))]
        self.assertEqual([row['final_outcome'] for row in self.apply(rows)], ['awaiting_recording'] * 2)

    def test_watch_lookup_only_uses_eligible_occurrences_and_source_identity(self):
        rows = [self.row('before', self.switch - timedelta(days=1)),
                self.row('after', self.switch + timedelta(days=1), attendance_source_occurrence_id='SOURCE-OCC')]
        with patch('curriculum_api.recording_views.fully_watched_occurrences', return_value={'SOURCE-OCC'}) as watched:
            for kind in ('commercial', 'apprenticeship'):
                with self.subTest(kind=kind):
                    self.source.learner_type = kind
                    result = recorded.apply_recorded_attendance(rows, self.source, now=self.now)
                    watched.assert_called_with(kind, 123, {'SOURCE-OCC'})
                    self.assertEqual(result[0], rows[0])
                    self.assertEqual(result[1]['final_outcome'], 'recorded')

    def test_bulk_register_uses_same_cutoff_without_replacing_raw_absence(self):
        from curriculum_api.attendance.infrastructure import recorded_outcomes as bulk

        rows = [self.row('before', self.switch - timedelta(days=1)),
                self.row('after', self.switch + timedelta(days=1))]
        records = [{'recordKey': f'live:{index}', 'learnerId': 'EXAMPLE', 'attendance': 'absent',
                    'source': 'live', 'occurrenceId': row['occurrence_id'],
                    'sessionDate': row['session_date'].isoformat()} for index, row in enumerate(rows, 1)]
        occurrences = [{'id': row['occurrence_id'], 'scheduled_start': row['scheduled_start'],
                        'scheduled_end': row['scheduled_end'], 'status': 'completed'} for row in rows]
        original = deepcopy(records)
        with patch.object(bulk, 'register_context', return_value={}), \
                patch.object(bulk, 'recorded_sources', return_value={'EXAMPLE': self.source}), \
                patch.object(bulk, 'manual_corrections', return_value=set()), \
                patch.object(bulk.LiveSessionOccurrence.objects, 'filter') as query, \
                patch('curriculum_api.recording_views.fully_watched_occurrences', return_value=set()):
            query.return_value.values.return_value = occurrences
            result = bulk.apply_recorded_outcomes(records)
        self.assertEqual(result[0], original[0])
        self.assertEqual(result[1]['attendance'], 'absent')
        self.assertEqual(result[1]['effectiveAttendance'], 'awaiting_recording')
        self.assertEqual(records, original)
