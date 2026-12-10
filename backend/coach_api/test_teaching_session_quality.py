"""Whole-session teaching audits through calendar Quality; no external I/O."""
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3
from types import SimpleNamespace
from urllib.parse import urlencode
from uuid import uuid4
from unittest.mock import patch

from django.db import connections
from django.test import RequestFactory, SimpleTestCase

from curriculum_api import teaching_quality as lecture_api
from login import permissions
from . import quality_review_api as api, quality_review_store as store
from .quality_form_definition import default_definition
from .recordings_calendar_media import calendar_context, calendar_record

SCOPE = {'moduleId': 'module-one', 'seriesId': 'series-one', 'occurrenceId': 'occurrence-one'}


def answers(definition):
    return {'header': {'employer': '', 'programme': 'Synthetic programme', 'activityDate': '2026-11-02'},
        'criteria': {q['id']: {'rating': 'green', 'evidence': 'Observed synthetic class evidence.'}
                     for s in definition['sections'] for q in s['criteria'] if q['type'] == 'rating'},
        'answers': {q['id']: 'Synthetic session context.' for s in definition['sections']
                    for q in s['criteria'] if q['type'] == 'textarea'},
        'actions': [], 'images': {}, 'sources': ['recording'], 'attachments': {}}


class SQLiteAdapter:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params=()):
        sql = sql.replace('lms_quality.', '').replace(' FOR UPDATE', '').replace(' ~* ', ' REGEXP ')
        if 'jsonb_each(' in sql:
            # Review lists aggregate ratings in a scalar subquery as well as
            # lateral joins. Translate both forms for this isolated SQLite DB.
            sql = (sql.replace('LEFT JOIN LATERAL ', 'LEFT JOIN ')
                   .replace('jsonb_each(', 'json_each(')
                   .replace(' AS criterion(key,value)', ' AS criterion')
                   .replace("'{}'::jsonb", "'{}'").replace('jsonb_build_object(', 'json_object('))
        params = list(params)
        if 'ANY(%s::uuid[])' in sql:
            values = params.pop()
            sql = sql.replace('=ANY(%s::uuid[])', ' IN (' + ','.join('%s' for _ in values) + ')')
            params.extend(values)
        values = [json.dumps(value.obj) if hasattr(value, 'obj') else value for value in params]
        return self.connection.execute(sql.replace('%s', '?'), values)


class TeachingSessionQualityTests(SimpleTestCase):
    def setUp(self):
        assert all(value['ENGINE'] == 'django.db.backends.sqlite3' for value in connections.databases.values())
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = lambda cursor, row: dict(zip([c[0] for c in cursor.description], row))
        self.db.create_function('octet_length', 1, len)
        self.db.create_function('jsonb_array_length', 1, lambda value: len(json.loads(value)))
        self.db.create_function('regexp', 2, lambda pattern, value: bool(re.search(pattern.replace(r'\y', r'\b'), value or '', re.I)))
        for version in (1, 2):
            sql = (Path(__file__).parent / 'sql' / f'coaching_quality_v{version}.sql').read_text()
            sql = re.sub(r'CREATE SCHEMA[^;]+;|COMMENT ON SCHEMA[^;]+;', '', sql)
            sql = sql.replace('learner_id text NOT NULL', 'learner_id text').replace('learner_name text NOT NULL', 'learner_name text')
            self.db.executescript(sql.replace('lms_quality.', ''))
        @contextmanager
        def connect(**kwargs):
            with self.db:
                yield SQLiteAdapter(self.db)
        self.enterContext(patch.object(store, 'connect', side_effect=connect))
        self.addCleanup(self.db.close)
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Network forbidden')))
        self.factory = RequestFactory()
        self.staff = SimpleNamespace(id=1, email='reviewer@example.invalid', username='Reviewer', access='curriculum', access_extra='')
        self.enterContext(patch.object(api, '_staff', return_value=self.staff))
        def authenticate(request):
            request.login_account = SimpleNamespace(subject_id=1, subject_type='staff', role='staff')
            return request.login_account
        self.enterContext(patch.object(permissions, 'authenticate_request', side_effect=authenticate))
        self.enterContext(patch.object(permissions, '_accesses_of', return_value=frozenset({'curriculum'})))
        row = {'module_title': 'Synthetic module lecture', 'tutor_name': 'Synthetic Tutor', 'tutor_email': 'tutor@example.invalid',
               'programme_name': 'Synthetic programme', 'cohort_name': 'Cohort A', 'group_name': 'Group A',
               'scheduled_start': '2026-11-02T10:00:00Z', 'scheduled_end': '2026-11-02T11:00:00Z'}
        self.enterContext(patch.object(lecture_api.session_results, 'read', return_value=[row]))
        self.record = calendar_record(calendar_context('tutor@example.invalid', 'event-one',
            '2026-11-02T10:00:00Z', '2026-11-02T11:00:00Z'))
        self.authorised = self.enterContext(patch.object(api, '_authorised_record', return_value=(self.record, None)))
        self.enterContext(patch.object(api, '_coaches', return_value=[{'email': 'tutor@example.invalid', 'name': 'Synthetic Tutor'}]))
        self.learners = self.enterContext(patch.object(api, '_learners', return_value=[]))
        self.enterContext(patch.object(api, 'source_details', return_value=None))

    def request(self, method='get', **changes):
        if method == 'get':
            return self.factory.get('/quality/context', {'reviewType': 'FORM_TEACHING', **changes})
        value = {'expectedVersion': 0, 'requestId': str(uuid4()), 'reviewType': 'FORM_TEACHING',
                 'templateVersion': 1, 'status': 'draft', 'form': answers(default_definition('FORM_TEACHING'))}
        value.update(changes)
        request = getattr(self.factory, method)('/quality/reviews', data=json.dumps(value), content_type='application/json')
        request._dont_enforce_csrf_checks = True
        return request

    def save(self, **changes):
        response = api.reviews(self.request('post', **changes))
        self.assertEqual(response.status_code, 201, response.content)
        return json.loads(response.content)['review']

    def test_opens_and_completes_without_caseload_or_learner_and_prepares_pdf(self):
        response = api.review_context(self.request())
        self.assertEqual(response.status_code, 200)
        value = json.loads(response.content)
        self.assertIsNone(value['snapshot']['learner'])
        self.assertEqual(value['learners'], [])
        self.assertEqual(value['snapshot']['scope'], 'teaching')
        saved = self.save(status='completed')
        self.assertIsNone(saved['learner'])
        self.assertFalse(store.queues_quality_ticket(saved))
        document = store.read_document(saved['id'], saved['version'])
        self.assertIsNotNone(document)
        from io import BytesIO
        from pypdf import PdfReader
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(bytes(document['content']))).pages)
        for expected in ('Teaching Session Feedback Form', 'Whole session', 'Synthetic Tutor'):
            self.assertIn(expected, text)
        self.learners.assert_not_called()

    def test_retry_reopen_update_and_conflict_preserve_the_session_and_history(self):
        request_id = str(uuid4())
        first = self.save(requestId=request_id)
        self.assertEqual(self.save(requestId=request_id), first)
        self.assertEqual(json.loads(api.review_context(self.request()).content)['review'], first)
        changed = deepcopy(first['form'])
        changed['answers']['session-context'] = 'Updated whole-class observation.'
        response = api.review_detail(self.request('put', expectedVersion=1, form=changed, status='completed'), first['id'])
        self.assertEqual(response.status_code, 200, response.content)
        second = json.loads(response.content)['review']
        self.assertEqual(second['version'], 2)
        self.assertEqual(second['status'], 'completed')
        self.assertEqual(second['scope'], 'teaching')
        self.assertEqual(second['meeting'], first['meeting'])
        self.assertIsNone(second['learner'])
        self.assertEqual(store.read_revision(first['id'], 1), first)
        self.assertEqual(api.review_detail(self.request('put', expectedVersion=1), first['id']).status_code, 409)

    def test_learner_forms_permissions_csrf_and_verified_meeting_are_still_required(self):
        for kind in ('MCM', 'PR', 'FORM_MONTHLY_COACHING', 'FORM_SAFEGUARDING'):
            self.assertEqual(api.reviews(self.request('post', reviewType=kind)).status_code, 400)
        self.assertEqual(api.reviews(self.request('post', learnerId='1')).status_code, 400)
        incomplete = answers(default_definition('FORM_TEACHING')); incomplete['answers'] = {}
        self.assertEqual(api.reviews(self.request('post', status='completed', form=incomplete)).status_code, 400)
        request = self.request('post'); request._dont_enforce_csrf_checks = False
        self.assertEqual(api.reviews(request).status_code, 403)
        for access in ('coach', 'tutor', 'learner', 'employer'):
            self.staff.access = access
            self.assertEqual(api.reviews(self.request('post')).status_code, 403)
        self.staff.access = 'curriculum'
        self.authorised.return_value = (None, api._response({'error': 'Not accessible'}, 403))
        self.assertEqual(api.reviews(self.request('post')).status_code, 403)
        self.assertEqual(self.db.execute('SELECT count(*) AS n FROM review').fetchone()['n'], 0)

    def test_session_review_appears_in_meeting_and_quality_lists_without_module_lectures(self):
        first = self.save()
        request = self.request('post')
        request.GET = self.factory.get('/?' + urlencode(SCOPE)).GET
        lecture_response = lecture_api.teaching_review(request)
        self.assertEqual(lecture_response.status_code, 200, lecture_response.content)
        meeting_rows, _ = store.reviews_for_meeting(first['meeting']['id'])
        rows, _ = store.list_reviews('2026-11-01', '2026-12-01', review_type='FORM_TEACHING')
        self.assertEqual([str(row['id']) for row in meeting_rows], [first['id']])
        self.assertEqual([str(row['id']) for row in rows], [first['id']])
        self.assertEqual(rows[0]['review_type'], 'FORM_TEACHING')
        self.assertEqual(json.loads(rows[0]['rating_counts']), {
            'gold': 0, 'green': len(first['form']['criteria']), 'amber': 0, 'red': 0, 'na': 0,
        })
        for row in meeting_rows:
            row['updated_at'] = datetime.fromisoformat(row['updated_at'])
        with patch.object(store, 'reviews_for_meeting', return_value=(meeting_rows, None)):
            response = api.reviews(self.factory.get('/quality/reviews', {'meetingId': first['meeting']['id']}))
        value = json.loads(response.content)['reviews'][0]
        self.assertIsNone(value['learnerId'])
        self.assertEqual(value['learnerName'], 'Whole session')

    def test_identity_is_independent_of_learners_and_other_meetings(self):
        first = self.save()
        self.record.graph_event_id = 'another-event'
        second = self.save()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(store.read_review(review_id=first['id']), first)

    def test_duration_correction_reopens_the_same_audit_and_preserves_history(self):
        first = self.save()
        start, end = self.record.calendar_window
        self.record.calendar_window = (start, end + timedelta(minutes=30))
        response = api.review_context(self.request())
        self.assertEqual(response.status_code, 200)
        value = json.loads(response.content)
        self.assertEqual(value['snapshot']['meeting']['id'], first['meeting']['id'])
        self.assertEqual(value['review'], first)
        second = self.save(expectedVersion=1)
        self.assertEqual(second['id'], first['id'])
        self.assertEqual(second['version'], 2)
        self.assertEqual(store.read_revision(first['id'], 1), first)
        self.assertEqual(self.db.execute('SELECT count(*) AS n FROM review').fetchone()['n'], 1)

    def test_saved_learner_teaching_audits_keep_their_learner_and_original_identity(self):
        old = {'identity': 'a' * 64, 'templateId': 'portfolio-sampling-v1',
               'coach': {'email': 'tutor@example.invalid', 'name': 'Synthetic Tutor'},
               'learner': {'id': '1', 'name': 'Synthetic Learner'},
               'meeting': {'eventId': 'event-one', 'startsAt': '2026-11-02T10:00:00Z', 'endsAt': '2026-11-02T11:00:00Z', 'title': 'Synthetic session'},
               'reviewType': 'FORM_TEACHING', 'definition': default_definition('FORM_TEACHING'),
               'form': answers(default_definition('FORM_TEACHING')), 'status': 'draft',
               'reviewer': {'id': 'staff:1', 'name': 'Synthetic Reviewer'}}
        first = store.save_review(old, expected=0, request_id=str(uuid4()), actor='staff:1')
        response = api.review_detail(self.request('put', expectedVersion=1, learnerId=first['learner']['id']), first['id'])
        self.assertEqual(response.status_code, 200, response.content)
        saved = json.loads(response.content)['review']
        self.assertEqual(saved['learner'], first['learner'])
        self.assertEqual(saved['identity'], first['identity'])
        self.assertEqual(store.read_revision(first['id'], 1), first)
