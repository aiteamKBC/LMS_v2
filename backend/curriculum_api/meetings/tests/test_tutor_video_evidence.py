"""Association and ambiguity checks using synthetic Microsoft records only."""
import unittest
from unittest.mock import Mock

from ...tutor_video_evidence import participants, saved_cues


SOURCE = 'https://graph.microsoft.com/v1.0/users/owner/onlineMeetings/meeting/recordings/recording/content'
BASE = 'https://graph.microsoft.com/v1.0'
START = '2026-11-29T10:00:00Z'
END = '2026-11-29T11:00:00Z'


class TutorEvidenceTests(unittest.TestCase):
    def test_cues_follow_explicit_correlation_and_recording_offset(self):
        recording = {'id': 'rec', 'artifact_type': 'recording', 'content_correlation_id': 'call-one',
                     'created_datetime': '2026-11-29T10:02:00Z'}
        transcript = {'id': 'vtt', 'artifact_type': 'transcript', 'content_correlation_id': 'call-one',
                      'created_datetime': START, 'metadata': {'lmsTranscriptTimeline': {
                          'version': 1, 'cues': [{'speaker': 'Example Tutor', 'start': 130, 'end': 140,
                                                 'text': 'Private words must not enter the scorer.'}]}}}
        other = {**transcript, 'id': 'wrong', 'content_correlation_id': 'other-call'}
        self.assertEqual(saved_cues(recording, [other, recording, transcript]),
                         [{'speaker': 'Example Tutor', 'start': 10.0, 'end': 20.0}])

    def test_missing_timeline_does_not_invent_speakers(self):
        recording = {'id': 'rec', 'artifact_type': 'recording', 'content_correlation_id': 'one',
                     'created_datetime': START}
        transcript = {'id': 'vtt', 'artifact_type': 'transcript', 'content_correlation_id': 'one',
                      'created_datetime': START, 'metadata': {}}
        self.assertEqual(saved_cues(recording, [recording, transcript]), [])

    def test_all_attendance_pages_are_read_and_join_intervals_are_preserved(self):
        report = {'id': 'report', 'meetingStartDateTime': START, 'meetingEndDateTime': END}
        row = {'identity': {'id': 'person', 'displayName': 'Example Tutor'}, 'role': 'Presenter',
               'attendanceIntervals': [{'joinDateTime': START, 'leaveDateTime': END}]}
        get = Mock(side_effect=[{'value': [report]}, {'value': [row], '@odata.nextLink': BASE + '/next'},
                                {'value': [{**row, 'identity': {'id': 'learner', 'displayName': 'Example Learner'},
                                            'role': 'Attendee'}]}])
        people, reason = participants(SOURCE, {'created_datetime': START, 'end_datetime': END},
                                      graph_get=get, graph_base=BASE)
        self.assertEqual((len(people), reason, get.call_count), (2, '', 3))
        self.assertEqual(people[0]['intervals'], [(0, 3600)])

    def test_equally_overlapping_reports_are_ambiguous(self):
        report = {'id': 'report', 'meetingStartDateTime': START, 'meetingEndDateTime': END}
        get = Mock(return_value={'value': [report, {**report, 'id': 'other'}]})
        self.assertEqual(participants(SOURCE, {'created_datetime': START, 'end_datetime': END},
                                     graph_get=get, graph_base=BASE), ([], 'attendance_report_ambiguous'))
        get.assert_called_once()

    def test_missing_recording_times_prevent_attendance_guessing(self):
        get = Mock()
        self.assertEqual(participants(SOURCE, {}, graph_get=get, graph_base=BASE),
                         ([], 'recording_timing_unavailable'))
        get.assert_not_called()

    def test_conflicting_participant_identity_cannot_seed_a_camera(self):
        report = {'id': 'report', 'meetingStartDateTime': START, 'meetingEndDateTime': END}
        row = {'identity': {'id': 'person', 'displayName': 'Example Tutor'}, 'role': 'Presenter'}
        get = Mock(side_effect=[{'value': [report]}, {'value': [row, {**row, 'role': 'Attendee'}]}])
        people, _ = participants(SOURCE, {'created_datetime': START, 'end_datetime': END},
                                  graph_get=get, graph_base=BASE)
        self.assertTrue(people[0]['service_account'])
