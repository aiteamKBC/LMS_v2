"""Reading notebook persistence on the guarded disposable PostgreSQL runner.

``"Learner".reading_workspaces`` is provisioned outside this repository. The
fixture below recreates its verified shape (columns, composite key, account
foreign key and check constraints) inside the loopback ``test_`` database
only, so writes, ownership and revision conflicts run against real PostgreSQL
semantics without touching any shared database.
"""
import json
import threading
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.db import connections
from django.test import RequestFactory, TransactionTestCase

from login.models import LoginAccount

from . import reading_workspaces as workspaces

COMPONENT = 'st07-reading'
CONTENT = '<p>Synthetic canonical reading for ST-07.</p>'
FIXTURE_DDL = '''
CREATE TABLE IF NOT EXISTS "Learner".reading_workspaces (
    account_id bigint NOT NULL REFERENCES login."Login_accounts"(id) ON DELETE CASCADE,
    component_ref varchar(100) NOT NULL,
    document_version varchar(64) NOT NULL CHECK (document_version ~ '^[a-f0-9]{64}$'),
    preferences jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(preferences) = 'object'),
    notes jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(notes) = 'array'),
    revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, component_ref, document_version)
)'''


def _parsed(value):
    return json.loads(value) if isinstance(value, str) else value


@skipUnless(settings.USE_DISPOSABLE_POSTGRES_TEST, 'requires disposable PostgreSQL')
class ReadingWorkspacePostgreSQLTests(TransactionTestCase):
    databases = {'default', 'enrolment'}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        connection = connections['enrolment']
        config = connection.settings_dict
        if (connection.vendor != 'postgresql'
                or str(config.get('HOST') or '').lower() not in {'127.0.0.1', 'localhost'}
                or not str(config.get('NAME') or '').startswith('test_')):
            raise RuntimeError('Reading workspace tests require a loopback test_-prefixed database.')
        with connection.cursor() as cursor:
            cursor.execute('SELECT to_regclass(%s)', ['login."Login_accounts"'])
            if cursor.fetchone()[0] is None:
                raise RuntimeError('The disposable runner did not provision login."Login_accounts".')
            cursor.execute(FIXTURE_DDL)

    def setUp(self):
        self.content = CONTENT
        self.learners = {}
        for learner_id in (970701, 970702):
            account = LoginAccount.objects.using('default').create(
                subject_type='learner', subject_id=learner_id, role='learner',
                email=f'st07-{learner_id}@example.invalid', display_name='Synthetic learner')
            self.learners[learner_id] = account
        self.current = self.learners[970701]
        self.enterContext(patch('login.permissions._auth_gate_enabled', return_value=True))
        self.enterContext(patch('login.permissions.authenticate_request', side_effect=lambda _request: self.current))
        self.enterContext(patch.object(workspaces, '_authorised_reading',
                                       side_effect=lambda *_args: {'componentId': COMPONENT, 'contentHtml': self.content}))

    def tearDown(self):
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('DELETE FROM "Learner".reading_workspaces WHERE component_ref LIKE %s', ['st07-%'])
        LoginAccount.objects.using('default').filter(email__startswith='st07-').delete()
        super().tearDown()

    def call(self, method='get', learner_id=970701, body=None):
        path = f'/learner_api/reading-workspaces/apprenticeship/{learner_id}/{COMPONENT}/'
        factory = RequestFactory()
        request = (factory.put(path, data=json.dumps(body), content_type='application/json',
                               HTTP_X_REQUESTED_WITH='XMLHttpRequest')
                   if method == 'put' else factory.get(path))
        response = workspaces.reading_workspace(request, kind='apprenticeship', pk=learner_id, component_id=COMPONENT)
        return response.status_code, json.loads(response.content)

    def save(self, revision, notes, learner_id=970701, version=None):
        return self.call('put', learner_id, {
            'documentVersion': version or workspaces.document_version(self.content),
            'revision': revision, 'notes': notes,
        })

    def row(self, account):
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('SELECT notes, preferences, revision FROM "Learner".reading_workspaces '
                           'WHERE account_id=%s AND component_ref=%s', [account.id, COMPONENT])
            # Django's PostgreSQL backend returns raw-cursor jsonb as text.
            return [(_parsed(notes), _parsed(preferences), revision) for notes, preferences, revision in cursor.fetchall()]

    def test_create_edit_delete_and_restore_notes(self):
        status, empty = self.call()
        self.assertEqual((status, empty['revision'], empty['notes']), (200, 0, []))

        status, created = self.save(0, [{'id': 'n1', 'text': 'First note', 'passage': 'Quoted passage'}])
        self.assertEqual((status, created['revision']), (200, 1))
        status, edited = self.save(1, [{'id': 'n1', 'text': 'Edited note', 'passage': 'Quoted passage'},
                                       {'id': 'n2', 'text': 'Second note'}])
        self.assertEqual((status, edited['revision']), (200, 2))
        self.assertEqual(edited['notes'][0]['createdAt'], created['notes'][0]['createdAt'])
        status, deleted = self.save(2, [{'id': 'n2', 'text': 'Second note'}])
        self.assertEqual((status, [note['id'] for note in deleted['notes']]), (200, ['n2']))

        status, restored = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(restored['revision'], 3)
        self.assertEqual(restored['notes'], deleted['notes'])

    def test_notes_never_rewrite_existing_preferences(self):
        self.save(0, [{'id': 'n1', 'text': 'Note'}])
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('UPDATE "Learner".reading_workspaces SET preferences=%s::jsonb WHERE account_id=%s',
                           [json.dumps({'fontSize': 20}), self.current.id])
        self.save(1, [{'id': 'n1', 'text': 'Changed'}])
        (notes, preferences, revision), = self.row(self.current)
        self.assertEqual(preferences, {'fontSize': 20})
        self.assertEqual((notes[0]['text'], revision), ('Changed', 2))

    def test_stale_revision_is_refused_and_returns_the_current_notebook(self):
        self.save(0, [{'id': 'n1', 'text': 'Window A'}])
        self.save(1, [{'id': 'n1', 'text': 'Window A again'}])
        status, payload = self.save(1, [{'id': 'n1', 'text': 'Window B (stale)'}])
        self.assertEqual(status, 409)
        self.assertEqual(payload['code'], 'revision_conflict')
        self.assertEqual(payload['workspace']['revision'], 2)
        self.assertEqual(payload['workspace']['notes'][0]['text'], 'Window A again')
        self.assertEqual(self.row(self.current)[0][0][0]['text'], 'Window A again')

    def test_two_first_saves_create_exactly_one_notebook(self):
        self.assertEqual(self.save(0, [{'id': 'a', 'text': 'Tab one'}])[0], 200)
        status, payload = self.save(0, [{'id': 'b', 'text': 'Tab two'}])
        self.assertEqual((status, payload['code']), (409, 'revision_conflict'))
        self.assertEqual(len(self.row(self.current)), 1)

    def test_concurrent_saves_of_one_revision_commit_once(self):
        self.save(0, [{'id': 'n1', 'text': 'Base'}])
        results = []
        barrier = threading.Barrier(2)

        def write(text):
            try:
                barrier.wait(timeout=10)
                results.append(self.save(1, [{'id': 'n1', 'text': text}])[0])
            finally:
                connections.close_all()

        threads = [threading.Thread(target=write, args=(text,)) for text in ('Tab one', 'Tab two')]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(sorted(results), [200, 409])
        (_notes, _preferences, revision), = self.row(self.current)
        self.assertEqual(revision, 2)

    def test_notes_are_isolated_between_learner_accounts(self):
        self.save(0, [{'id': 'n1', 'text': 'Private to learner one'}])
        self.current = self.learners[970702]
        status, other = self.call(learner_id=970702)
        self.assertEqual((status, other['notes'], other['revision']), (200, [], 0))
        self.assertEqual(self.call(learner_id=970701)[0], 404)
        self.assertEqual(self.save(1, [], learner_id=970701)[0], 404)
        self.assertEqual(self.row(self.learners[970701])[0][0][0]['text'], 'Private to learner one')

    def test_staff_preview_cannot_read_or_change_learner_notes(self):
        self.save(0, [{'id': 'n1', 'text': 'Private'}])
        self.current = SimpleNamespace(id=1, role='admin', subject_type='staff', subject_id=1, email='admin@example.invalid')
        self.assertEqual(self.call()[0], 403)
        self.assertEqual(self.save(1, [])[0], 403)
        self.assertEqual(self.row(self.learners[970701])[0][0][0]['text'], 'Private')

    def test_a_revised_reading_starts_a_separate_notebook(self):
        old_version = workspaces.document_version(self.content)
        self.save(0, [{'id': 'n1', 'text': 'Notes on version one'}])
        self.content = '<p>Revised canonical reading.</p>'
        status, current = self.call()
        self.assertEqual((status, current['notes'], current['revision']), (200, [], 0))
        self.assertNotEqual(current['documentVersion'], old_version)
        status, payload = self.save(1, [], version=old_version)
        self.assertEqual((status, payload['code']), (409, 'document_version_changed'))
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('SELECT notes FROM "Learner".reading_workspaces WHERE document_version=%s', [old_version])
            self.assertEqual(_parsed(cursor.fetchone()[0])[0]['text'], 'Notes on version one')
