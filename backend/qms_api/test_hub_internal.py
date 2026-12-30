"""Executive aggregates. All source reads are synthetic and isolated."""
from datetime import date
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from .hub_internal import summarise, action_counts
from .hub_views import hub


class InternalTests(SimpleTestCase):
    def test_permission_projection_and_cutoff(self):
        request = RequestFactory().get('/', {'focus': 'internal'})
        records = [dict(type='Survey', date='2026-04-02', name='private', score=score, tForm=i == 0)
                   for i, score in enumerate([0, 49, 50, None])]
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
                patch('login.permissions._accesses_of', return_value={'coach'}) as grants, \
                patch.dict('qms_api.hub_views.READERS', feedback=lambda: {'responses': records}):
            self.assertEqual(hub(request, 'feedback').status_code, 403)
            grants.return_value = {'super-admin'}
            self.assertEqual(hub(request, 'session').status_code, 404)
            response = hub(request, 'feedback')
            self.assertIn('no-store', response['Cache-Control'])
            self.assertNotIn(b'private', response.content)
            self.assertEqual(json.loads(response.content)['rows'][0]['values'],
                             dict(total=4, red=2, tests=1, testRed=1))

    def test_overall_and_individual_criteria_are_separate(self):
        records = [dict(date='2026-03-02', kind='PR', old=report) for report in [
            None, dict(rag='green', metrics=[['Duration', 'red'], ['Duration', 'red']]),
            dict(rag='red', metrics=[]), dict(rag='green', metrics=[])]]
        bucket, = summarise('sessions', dict(sessions=records))['rows']
        self.assertEqual(bucket['values'], dict(total=3, red=1, amber=0))
        self.assertEqual(bucket['metrics'], {'Duration': 1})

    @patch('qms_api.hub_internal.human_teaching', return_value=[dict(date=None, ratings=['amber', 'na'])])
    def test_one_review_counted_once(self, _):
        records = [dict(date=None, kind='PR', status=status, metrics=[('a', 'red'), ('b', 'amber')])
                   for status in ('draft', 'completed')]
        rows = summarise('history', dict(history=records))['rows']
        self.assertEqual(rows[0]['values'], dict(total=1, amber=1, red=0, base=1))
        self.assertEqual(rows[1]['values'], dict(total=1, amber=0, red=1, drafts=1))

    @patch('qms_api.hub_internal.teaching_ratings', return_value=({'a': {'amber': 1, 'green': 2}}, {}))
    def test_held_sessions_only(self, _):
        records = [dict(id='a', heldSeconds=duration, score='Completed') for duration in (None, 1200)]
        for row in records:
            row['date'] = date(2026, 3, 1)
        bucket, = summarise('teaching', dict(teaching=records))['rows']
        self.assertEqual(bucket['values'], dict(total=1, analysed=1, base=3, red=0, amber=1))

    def test_failed_pending_unanswered_and_score_only(self):
        bad = dict(state='ready', rating='Bad', score=None)
        records = [dict(date=None, answered=True, recordings=[
            bad, dict(state='ready', rating=None, score=2), dict(state='error'), dict(state=None)]),
            dict(date=None, answered=False, recordings=[bad])]
        bucket, = summarise('calls', dict(calls=records))['rows']
        self.assertEqual(bucket['values'], dict(total=2, answered=1, clips=5, analysed=3, base=1,
                                                red=1, numeric=1, unrated=1, failed=1, waiting=1))

    def test_undated_open_tickets_are_not_overdue(self):
        result = action_counts(dict(tickets=[dict(status='Open', due=None, owner='', priority='High'),
                                            dict(status='Resolved')], findings=[], plans=[]))
        self.assertEqual(result, dict(tickets=1, ticketsUndated=1, open=1, urgent=1))
