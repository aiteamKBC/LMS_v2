"""Real notebook SQL/write flows against an isolated in-memory fixture only."""
from contextlib import contextmanager
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from django.test import RequestFactory
from learner_api import reading_workspaces as workspaces
from learner_api import reading_document_identity as identity


class NotebookFixture:
    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.execute('''CREATE TABLE notebook (
            account_id integer, component_ref text, document_version text,
            notes text, revision integer, created_at text, updated_at text,
            PRIMARY KEY(account_id,component_ref,document_version))''')

    @contextmanager
    def cursor(self):
        yield self

    def execute(self, sql, params):
        # Execute the production insert/CAS update, adapting PostgreSQL-only
        # type casts and clock syntax to this standalone SQLite connection.
        sql = sql.replace(workspaces.TABLE, 'notebook').replace('%s', '?')
        sql = sql.replace('::jsonb', '').replace('now()', 'CURRENT_TIMESTAMP')
        self.current = self.db.execute(sql, params)

    def fetchone(self):
        return self.current.fetchone()


class NotebookSqlFlowTests(TestCase):
    def setUp(self):
        self.fixture = NotebookFixture()
        self.addCleanup(self.fixture.db.close)
        self.account = SimpleNamespace(id=501, role='learner', subject_id=7, subject_type='learner')
        self.reading = {'componentId': 'C1', 'contentHtml': '<p>Synthetic risk reading.</p>'}
        self.version = workspaces.document_version(self.reading['contentHtml'])
        self.enterContext(patch.object(workspaces, 'connections', {'enrolment': self.fixture}))
        self.enterContext(patch.object(workspaces, '_authorised_reading', side_effect=lambda *a: self.reading))
        self.enterContext(patch('login.permissions._auth_gate_enabled', return_value=True))
        def authenticate(request):
            request.login_account = self.account
            return self.account
        self.enterContext(patch('login.permissions.authenticate_request', side_effect=authenticate))

    def request(self, method='get', revision=0, notes=None, version=None, pk=7):
        factory = RequestFactory()
        payload = {'documentVersion': version or self.version, 'revision': revision,
            'notes': notes if notes is not None else [{'id': 'N1', 'text': 'Synthetic note'}]}
        request = getattr(factory, method)('/notebook/',
            data=json.dumps(payload) if method == 'put' else {}, content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        response = workspaces.reading_workspace(request, kind='commercial', pk=pk, component_id='C1')
        return response.status_code, json.loads(response.content)

    def test_create_reload_update_stale_retry_and_delete_notes(self):
        self.assertEqual(self.request()[1]['revision'], 0)
        status, created = self.request('put')
        self.assertEqual(status, 200)
        self.assertEqual(created['revision'], 1)
        self.assertEqual(self.request()[1]['notes'], created['notes'])
        self.assertEqual(self.request('put')[0], 409)
        status, updated = self.request('put', revision=1, notes=[{'id': 'N1', 'text': 'Edited note'}])
        self.assertEqual(status, 200)
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(updated['notes'][0]['createdAt'], created['notes'][0]['createdAt'])
        self.assertEqual(self.request('put', revision=1)[0], 409)
        self.assertEqual(self.request()[1]['notes'][0]['text'], 'Edited note')
        status, cleared = self.request('put', revision=2, notes=[])
        self.assertEqual((status, cleared['notes'], cleared['revision']), (200, [], 3))

    def test_other_account_document_and_learner_are_isolated(self):
        self.assertEqual(self.request('put')[0], 200)
        self.account.id = 502
        self.assertEqual(self.request()[1]['notes'], [])
        self.assertEqual(self.request('put', notes=[{'id': 'N2', 'text': 'Other account'}])[0], 200)
        self.account.id = 501
        self.assertEqual(self.request()[1]['notes'][0]['text'], 'Synthetic note')
        self.assertEqual(self.request(pk=8)[0], 404)
        self.reading['contentHtml'] = '<p>Changed synthetic content.</p>'
        self.assertEqual(self.request('put', revision=1)[0], 409)
        self.assertEqual(self.request()[1]['notes'], [])
        self.assertEqual(self.fixture.db.execute('SELECT count(*) FROM notebook').fetchone()[0], 2)

    def test_direct_pdf_notes_survive_reload_and_file_replacement_without_metadata(self):
        self.reading = {'componentId': 'C1', 'contentHtml': None,
                        'resourceUrl': '/curriculum_api/curriculum/uploads/module/reading.pdf'}
        original = b'%PDF-original synthetic reading'
        data = original
        self.version = hashlib.sha256(data).hexdigest()
        with patch.object(identity.upload_storage, 'open_stream',
                          side_effect=lambda _path: (iter([data]), len(data), 'application/pdf')):
            self.assertEqual(self.request()[1]['notes'], [])
            status, saved = self.request('put')
            self.assertEqual(status, 200)
            self.assertEqual(self.request()[1]['notes'], saved['notes'])
            before = self.fixture.db.execute('SELECT * FROM notebook').fetchall()
            data = b'%PDF-replacement synthetic reading'
            status, conflict = self.request('put', revision=1)
            self.assertEqual(status, 409)
            self.assertEqual(conflict['code'], 'document_version_changed')
            self.assertEqual(self.request()[1]['notes'], [])
            self.assertEqual(self.fixture.db.execute('SELECT * FROM notebook').fetchall(), before)
            data = original
            self.assertEqual(self.request()[1]['notes'], saved['notes'])

    def test_invalid_note_and_staff_write_leave_persisted_values_untouched(self):
        self.assertEqual(self.request('put')[0], 200)
        before = self.fixture.db.execute('SELECT * FROM notebook').fetchall()
        self.assertEqual(self.request('put', revision=1, notes=[{'id': 'N1', 'text': ''}])[0], 400)
        self.account.role = 'staff'
        self.assertEqual(self.request('put', revision=1)[0], 403)
        self.assertEqual(self.fixture.db.execute('SELECT * FROM notebook').fetchall(), before)
