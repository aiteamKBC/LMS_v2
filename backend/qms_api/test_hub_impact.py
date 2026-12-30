"""Only synthetic input, with SimpleTestCase preventing all DB use."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
import json

from django.test import RequestFactory, SimpleTestCase

from .hub_impact import highlights
from .hub_views import hub


class ImpactTests(SimpleTestCase):
    def test_existing_gate_and_projection(self):
        request = RequestFactory().get('/', {'focus': 'highlights'})
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
                patch('login.permissions._accesses_of', return_value={'coach'}) as grants, \
                patch.dict('qms_api.hub_views.READERS', feedback=lambda: {
                    'responses': [dict(date='2026-05-01', type='Survey', name='private', id='private',
                                       sentiment=s, tForm=i == 4) for i, s in enumerate(
                                           ['Positive', 'Neutral', 'Negative', 'Unscored', 'Positive'])]
                }):
            self.assertEqual(hub(request, 'feedback').status_code, 403)
            grants.return_value = {'super-admin'}
            for source in ['actions', 'lecture-calls', 'lecture', 'session']:
                self.assertEqual(hub(request, source).status_code, 404)
            result = hub(request, 'feedback')
            self.assertIn('no-store', result['Cache-Control'])
            self.assertNotIn(b'private', result.content)
            self.assertEqual(json.loads(result.content)['buckets'], [
                dict(date='2026-05-01', group='Survey', total=4, base=4, positive=1)])
            self.assertIn(b'private', hub(RequestFactory().get('/'), 'feedback').content)

    def test_calls_and_recordings_have_different_bases(self):
        calls = [dict(date='2026-03-04', answered=True, employee='private',
                      recordings=[dict(rating=x) for x in ('Excellent', 'Good', 'Bad', 'Not rated', None)]),
                 dict(date='2026-03-04', answered=False, recordings=[])]
        bucket, = highlights('calls', {'calls': calls})['buckets']
        self.assertEqual(bucket, dict(date='2026-03-04', group='', total=2, ratedCalls=1, answered=1,
                                      recorded=5, base=3, positive=2))

    def test_held_and_analysed(self):
        rows = [dict(date='2026-02-02', heldSeconds=duration, score='Completed', recordingLinked=False,
                     analysisStatus=state) for duration, state in [(None, ''), (120, ''), (120, 'failed')]]
        bucket, = highlights('teaching', {'teaching': rows})['buckets']
        self.assertEqual((bucket['total'], bucket['positive']), (2, 1))

    def test_review_counts_distinct_from_criteria(self):
        day = date(2026, 11, 2)
        ai = [dict(date=day, kind='PR', answers=answers) for answers in
              [[], [dict(rag='green'), dict(rag='amber')]]]
        bucket, = highlights('sessions', dict(sessions=ai, start=day))['buckets']
        self.assertEqual((bucket['total'], bucket['base'], bucket['positive']), (1, 2, 1))
        rows = [dict(date=day, kind='PR', status=status, metrics=[['a', 'gold'], ['b', None]])
                for status in ['draft', 'completed']]
        bucket, = highlights('history', dict(history=rows))['buckets']
        self.assertEqual((bucket['total'], bucket['base'], bucket['positive']), (1, 1, 1))
