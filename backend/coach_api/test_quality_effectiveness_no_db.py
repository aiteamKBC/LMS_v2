"""Synthetic coach effectiveness checks; no application database or external service."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from login import permissions
from login.identity import accesses_for_staff
from .quality_review_api import effectiveness, effectiveness_summary
from .quality_review_store import effectiveness_reviews


class CoachEffectivenessTests(SimpleTestCase):
    def test_summary_returns_only_rated_criteria_and_no_evidence_or_learner(self):
        row = {'id':'review-1','coach_email':'one@example.invalid','coach_name':'Coach One',
               'starts_at':datetime(2026,11,1,tzinfo=timezone.utc),'meeting_id':'meeting-1',
               'review_type':'FORM_MCM','form_title':'MCM quality',
               'sections':[{'criteria':[{'id':'planning','text':'Planning','type':'rating'},
                                        {'id':'comment','text':'Comment','type':'text'}]}],
               'criteria':{'planning':{'rating':'red','evidence':'Private learner information'},
                           'comment':{'rating':''}}}
        result = effectiveness_summary(row)
        self.assertEqual(result['criteria'], [{'id':'planning','label':'Planning','rating':'red'}])
        self.assertEqual(result['meetingKey'], 'meeting-1')
        self.assertNotIn('Private learner information', json.dumps(result))
        self.assertNotIn('learner', json.dumps(result).lower())

    def test_summary_decodes_json_columns_returned_as_text(self):
        row = {'id':'review-2','coach_email':'one@example.invalid','coach_name':'Coach One',
               'starts_at':datetime(2026,11,1,tzinfo=timezone.utc),'meeting_id':'meeting-2',
               'review_type':'FORM_MCM','form_title':'MCM quality',
               'sections':json.dumps([{'criteria':[{'id':'planning','text':'Planning','type':'rating'}]}]),
               'criteria':json.dumps({'planning':{'rating':'amber','evidence':'Private learner information'}})}
        result = effectiveness_summary(row)
        self.assertEqual(result['criteria'], [{'id':'planning','label':'Planning','rating':'amber'}])
        self.assertNotIn('Private learner information', json.dumps(result))

    def test_store_reads_only_completed_coaching_reviews_in_stable_pages(self):
        class Connection:
            def execute(self, statement, params):
                self.statement, self.params = statement, params
                return self
            def fetchall(self):
                return [{'id':index} for index in range(501)]

        @contextmanager
        def connected():
            yield connection

        connection = Connection()
        with patch('coach_api.quality_review_store.connect', side_effect=connected):
            rows, next_offset = effectiveness_reviews(500,500)
        self.assertEqual(len(rows),500)
        self.assertEqual(next_offset,1000)
        self.assertEqual(connection.params,[501,500])
        self.assertIn("r.status='completed'",connection.statement)
        self.assertIn("'scope','coaching'",connection.statement)
        self.assertIn('ORDER BY r.starts_at,r.id',connection.statement)
        self.assertIn("jsonb_build_object('rating', criterion.value->>'rating')",connection.statement)
        self.assertNotIn("r.payload->'form'->'criteria' AS criteria",connection.statement)

    def test_endpoint_requires_curriculum_access_and_rejects_invalid_paging(self):
        staff = SimpleNamespace(id=7,username='Reviewer',email='reviewer@example.invalid',access='curriculum',access_extra='')
        account = SimpleNamespace(role='staff',subject_type='staff',subject_id=7)
        factory = RequestFactory()
        def authenticate(request):
            request.login_account = account
            return account
        with patch.object(permissions,'authenticate_request',side_effect=authenticate), \
             patch.object(permissions,'_accesses_of',side_effect=lambda _: accesses_for_staff(staff)), \
             patch('coach_api.quality_review_api._staff',return_value=staff), \
             patch('coach_api.quality_review_api.store.effectiveness_reviews',return_value=([],None)) as listing:
            response = effectiveness(factory.get('/coach_api/coaching-recordings/quality/effectiveness'))
            self.assertEqual(response.status_code,200)
            self.assertEqual(json.loads(response.content),{'reviews':[],'nextOffset':None})
            self.assertEqual(effectiveness(factory.get('/coach_api/coaching-recordings/quality/effectiveness?pageSize=501')).status_code,400)
            staff.access = 'coach'
            self.assertEqual(effectiveness(factory.get('/coach_api/coaching-recordings/quality/effectiveness')).status_code,403)
            listing.assert_called_once_with(0,500)
