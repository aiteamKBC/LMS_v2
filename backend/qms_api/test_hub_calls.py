"""Synthetic cross-source identifiers only. No database or recording access."""
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from psycopg import OperationalError

from .hub_calls import lecture_calls, linked_calls
from .hub_detail import session_detail
from .hub_sources import START, UK, inventory, local_occurrence
from .hub_views import calls, hub, sessions


@override_settings(INTEGRATIONS_TEST_MODE=False)
class CallLinksTests(SimpleTestCase):
    def setUp(self):
        self.first = dict(id='one', lms={'booking': '21', 'graph_event_id': 'event', 'owner': 'owner'},
                          uniqueMeeting=True, meeting_id='meeting', kind='MCM', call_learner='learner',
                          call_review='reviews:91')
        self.second = dict(id='lms-12', lms={'booking': '22', 'graph_event_id': 'other', 'owner': 'owner'},
                           uniqueMeeting=True, kind='PR', call_learner='learner', call_review='instance:92')
        self.call = dict(id='91', employee='Example', date='2026-10-01', time='14:04',
                         answered=True, seconds=122, recordings=[119, None],
                         ref='event:event', owner='owner', learner='learner', kind='mcm')
        self.enterContext(patch.dict('os.environ', ENGAGEMENT_DATABASE_URL='mocked'))
        self.source = self.enterContext(patch('qms_api.hub_calls.external'))

    @patch('qms_api.hub_calls.lms')
    def test_attendance_calls_are_unique_across_tickets_and_keep_distinct_lectures(self, read):
        case = dict(self.call, ref='42', session_date='2026-09-30', module='Workshop', ledger='4')
        legacy = dict(case, ref='legacy-key', session_date='2026-09-24', ledger=None)
        self.source.return_value = [case, case, legacy]
        attendance = dict(ref='42', learner='learner', session_date=case['session_date'], title='Workshop',
                          id='one', date=case['session_date'], group='Group', ledger='4')
        read.return_value = [attendance, dict(attendance, id='two', ref=legacy['ref'],
                                              date=legacy['session_date'], session_date=legacy['session_date'])]
        result = lecture_calls()
        self.assertEqual(read.call_args.args[1], [['legacy-key'], [42]])
        self.assertEqual(result, {'lectureCalls': [
            dict(id='91', employee='Example', answered=True, date='2026-10-01', time='14:04', duration='2:02',
                 lectures=[dict(id='one', title='Workshop', group='Group', date='2026-09-30'),
                           dict(id='two', title='Workshop', group='Group', date='2026-09-24')])]})

    @patch('qms_api.hub_calls.lms')
    def test_attendance_requires_an_unambiguous_match_and_consistent_evidence(self, read):
        case = dict(self.call, ref='42', session_date='2026-09-30', module='Workshop', ledger='4')
        self.source.return_value = [case]
        row = dict(ref='42', learner='learner', session_date=case['session_date'], title='Workshop',
                   id='one', date=case['session_date'], group='Group', ledger='4')
        for mismatch in ({'ref': '43'}, {'learner': 'other'}, {'session_date': '2026-09-29'},
                         {'title': 'Different'}, {'ledger': '5'}, {'ledger': None}):
            with self.subTest(mismatch=mismatch):
                read.return_value = [dict(row, **mismatch)]
                self.assertEqual(lecture_calls(), {'lectureCalls': []})
        read.return_value = [row, dict(row, id='two')]
        self.assertEqual(lecture_calls(), {'lectureCalls': []})
        self.source.return_value = [dict(case, module=None)]
        read.return_value = [dict(row, title=None)]
        self.assertEqual(lecture_calls(), {'lectureCalls': []})

    def test_lecture_calls_distinguish_unavailable_and_empty_and_require_access(self):
        request = RequestFactory().get('/?role=super-admin')
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin')), \
                patch('login.permissions._accesses_of', return_value=set()) as access:
            self.assertEqual(hub(request, 'lecture-calls').status_code, 403)
            access.return_value = {'super-admin'}
            with patch.dict('os.environ', ENGAGEMENT_DATABASE_URL=''):
                self.assertEqual(json.loads(hub(request, 'lecture-calls').content), {'lectureCalls': None})
            self.source.assert_not_called()
            self.source.return_value = []
            result = hub(request, 'lecture-calls')
            self.assertEqual(json.loads(result.content), {'lectureCalls': []})
            self.assertIn('no-store', result['Cache-Control'])
            self.source.side_effect = OperationalError('offline')
            self.assertEqual(hub(request, 'lecture-calls').status_code, 503)

    @patch('qms_api.hub_calls.lms')
    def test_single_lecture_rechecks_identity_and_retains_shared_calls(self, read):
        day = '2026-10-01'
        case = dict(self.call, ref='42', session_date=day, module='Workshop', ledger=None)
        other = dict(case, ref='43', session_date='2026-09-24')
        self.source.return_value = [case, other, dict(other, id='92'),
                                    dict(case, id='93', ledger='wrong'), dict(case, id='94', learner='other')]
        row = dict(ref='42', learner='learner', session_date=day, title='Workshop',
                   id='one', date=day, group='Group', ledger='4')
        read.side_effect = [[{'session_date': day}], [row, dict(row, ref='43', id='two',
                                                               session_date=other['session_date'])]]
        calls_for_one = lecture_calls('one')['lectureCalls']
        self.assertEqual(read.call_args_list[0].args[1], ['one'])
        self.assertEqual(self.source.call_args.args[2], [[day]])
        self.assertEqual([c['id'] for c in calls_for_one], ['91'])
        self.assertEqual({r['id'] for r in calls_for_one[0]['lectures']}, {'one', 'two'})

    @patch('qms_api.hub_calls.lms', return_value=[])
    @patch('login.permissions._accesses_of', return_value=set())
    @patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin'))
    def test_single_lecture_call_request_requires_access_and_valid_id(self, auth, access, read):
        request = RequestFactory().get('/?id=OCC-one')
        self.assertEqual(hub(request, 'lecture-calls').status_code, 403)
        access.return_value = {'super-admin'}
        for key in ('', 'bad/key'):
            self.assertEqual(hub(RequestFactory().get('/', {'id': key}), 'lecture-calls').status_code, 400)
        read.assert_not_called()
        response = hub(request, 'lecture-calls')
        self.assertEqual(json.loads(response.content), {'lectureCalls': []})
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(read.call_args.args[1], ['OCC-one'])
        self.source.assert_not_called()

    def test_checked_scope_and_separate_booking_and_meeting(self):
        self.source.return_value = [dict(self.call, ref='meeting:meeting', owner=None),
                                    dict(self.call, id='92', ref='booking:22', kind='pr', recordings=[])]
        other = dict(self.first, id='third', meeting_id='third', call_review=None,
                     lms={'booking': '23', 'graph_event_id': 'third', 'owner': 'owner'})
        rows = linked_calls([self.first, self.second, other])
        self.assertEqual(rows['third'], [])
        self.assertEqual([c['id'] for c in rows['lms-12']], ['92'])
        self.assertEqual(rows['one'], [dict(id='91', employee='Example', date='2026-10-01',
                                           time='14:04', duration='2:02', answered=True, recordings=['1:59', ''])])
        self.source.assert_called_once()
        self.assertEqual(set(self.source.call_args.args[2][0]), {
            'event:event', 'event:other', 'event:third', 'meeting:meeting', 'meeting:third',
            'booking:21', 'booking:22', 'booking:23', 'reviews:91', 'instance:92'})

    def test_deduplicates_tickets_within_one_session_and_keeps_review_namespaces_separate(self):
        self.source.return_value = [self.call, dict(self.call, ref='reviews:91', owner=None),
                                    dict(self.call, ref='instance:92', kind='pr', owner=None, id='92'),
                                    dict(self.call, ref='instance:91', id='93')]
        rows = linked_calls([self.first, self.second])
        self.assertEqual([c['id'] for c in rows['one']], ['91'])
        self.assertEqual([c['id'] for c in rows['lms-12']], ['92'])

    def test_conflicting_keys_are_excluded_even_on_single_session_read(self):
        for override in ({'kind': 'pr'}, {'owner': 'someone'}, {'learner': 'another'}):
            self.source.return_value = [dict(self.call, **override)]
            self.assertEqual(linked_calls([self.first, self.second]), {'lms-12': []})
            self.assertEqual(linked_calls([self.first]), {})

    def test_no_fallback_match_or_claim_of_zero_coverage(self):
        self.assertEqual(linked_calls([dict(self.first, uniqueMeeting=False), dict(self.first, lms=None),
                                       dict(self.first, call_learner=None)]), {})
        with patch.dict('os.environ', ENGAGEMENT_DATABASE_URL=''):
            self.assertEqual(linked_calls([self.first]), {})
        self.source.assert_not_called()
        self.source.side_effect = OperationalError('offline')
        self.assertEqual(linked_calls([self.first]), {})

    def test_ambiguous_call_or_recording_identity_is_not_counted_as_zero(self):
        self.source.return_value = [self.call]
        self.assertEqual(linked_calls([self.first, dict(self.first, id='duplicate')]), {})
        self.source.return_value = [dict(self.call, recordings=None)]
        self.assertEqual(linked_calls([self.first]), {})

    def test_link_metadata_does_not_invalidate_an_existing_lms_report(self):
        booking = dict(self.first['lms'], event_type='mcr', scheduled_date=START, enrolment_id=1,
                       programme_id=2, instance_programme=2, ksb_profile_source_id=3)
        report = dict(booking='21', report_key='5', n=1, begins=datetime(2026, 10, 1, 9, tzinfo=UK),
                      ends=datetime(2026, 10, 1, 10, tzinfo=UK))
        version = local_occurrence(booking, report)['sourceVersion']
        enriched = dict(booking, event_key='key', native=True, call_learner='learner', call_review='instance:5')
        with patch('qms_api.hub_sources.lms', side_effect=[[], [enriched], [report]]), \
                patch('qms_api.hub_sources.external', return_value=[]), \
                patch('qms_api.hub_sources.apply_attendance'):
            row = next(inventory('lms-5'))
        self.assertEqual(row['sourceVersion'], version)
        self.assertEqual(row['call_review'], 'instance:5')
        self.assertEqual(row['call_learner'], 'learner')
        self.assertEqual(row['lms'], booking)

    def test_list_exposes_counts_only_and_detail_returns_same_verified_call(self):
        booking = dict(booking='21', owner_name='Coach', full_name='Example', programme='Course',
                       lifecycle_status='active', learner_key='4', owner='owner', event_type='mcr',
                       scheduled_date='2026-10-01', graph_event_id='event')
        row = dict(self.first, lms=booking, kind='MCM', block='', synced=True, native=True,
                   date='2026-10-01', ended=True, begins=None, ends=None, completed=False)
        review = dict(review_completed_at=None, completed_at=None, status='completed', email=None,
                      cohort=None, target_date=None, scheduled_date=row['date'])
        self.source.return_value = [self.call]
        with patch('qms_api.hub_views.inventory', return_value=[row]), \
                patch('qms_api.hub_views.current_analyses', return_value={}):
            summary = sessions()['sessions'][0]
        self.assertEqual(summary['callSummary'], dict(count=1, recorded=1))
        self.assertNotIn('calls', summary)
        with patch('qms_api.hub_detail.inventory', return_value=iter([row])), \
                patch('qms_api.hub_detail.current_analyses', return_value={}), \
                patch('qms_api.hub_detail.review_for', return_value=(review, [], None)), \
                patch('qms_api.hub_detail.lms', return_value=[]):
            detail = session_detail('one')
        self.assertEqual([c['id'] for c in detail['calls']], ['91'])

    def test_recordings_keep_individual_outcomes(self):
        item = dict(self.call, line=2, recordings=[
            dict(transcript='ready', rating='good', score=None),
            dict(transcript='pending', rating='bad', score=None)])
        with patch('qms_api.hub_views.external', return_value=[item]), \
                patch('qms_api.hub_views.excluded_profiles', return_value=[]):
            result = calls()['calls'][0]
        self.assertEqual(result['rating'], 'Good, Bad')
        self.assertTrue(result['transcript'])
        self.assertEqual(result['line'], 'Line 02')
        self.assertEqual(result['duration'], '2:02')

    def test_call_access_is_checked_before_external_read(self):
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin')), \
                patch('login.permissions._accesses_of', return_value=set()) as access, \
                patch('qms_api.hub_views.external', return_value=[]) as read:
            request = RequestFactory().get('/?role=super-admin')
            self.assertEqual(hub(request, 'calls').status_code, 403)
            read.assert_not_called()
            access.return_value = {'super-admin'}
            response = hub(request, 'calls')
            self.assertEqual(json.loads(response.content), {'calls': []})
            self.assertIn('no-store', response['Cache-Control'])
