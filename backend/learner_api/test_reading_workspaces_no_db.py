"""Reading notebook gates and validation; isolated settings, no database I/O.

Run with DJANGO_USE_SQLITE=true. Every path below returns before a cursor is
opened, and any database or network access fails the test.
"""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase

from learner_api import reading_workspaces as workspaces

COMPONENT = 'READING-1'
CONTENT = '<p>Synthetic canonical reading.</p>'
VERSION = workspaces.document_version(CONTENT)


class _ForbiddenConnections:
    def __getitem__(self, alias):
        raise AssertionError(f'Database access forbidden: {alias}')


def _account(**fields):
    base = dict(id=501, role='learner', subject_type='learner', subject_id=42, email='learner@example.invalid')
    base.update(fields)
    return SimpleNamespace(**base)


class ReadingWorkspaceGateTests(SimpleTestCase):
    def setUp(self):
        assert all(value['ENGINE'] == 'django.db.backends.sqlite3' for value in settings.DATABASES.values())
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Network forbidden')))
        self.enterContext(patch.object(workspaces, 'connections', _ForbiddenConnections()))
        self.enterContext(patch('login.permissions._auth_gate_enabled', return_value=True))
        self.account = _account()
        self.enterContext(patch('login.permissions.authenticate_request', side_effect=lambda _request: self.account))
        self.reading = self.enterContext(patch.object(
            workspaces, '_authorised_reading', return_value={'componentId': COMPONENT, 'contentHtml': CONTENT}))

    def call(self, method='get', learner_id=42, body=None, xhr=True):
        factory = RequestFactory()
        path = f'/learner_api/reading-workspaces/apprenticeship/{learner_id}/{COMPONENT}/'
        headers = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'} if xhr else {}
        if method == 'put':
            request = factory.put(path, data=json.dumps(body or {}), content_type='application/json', **headers)
        else:
            request = factory.get(path, **headers)
        return workspaces.reading_workspace(request, kind='apprenticeship', pk=learner_id, component_id=COMPONENT)

    def test_unauthenticated_caller_is_refused(self):
        self.account = None
        self.assertEqual(self.call().status_code, 401)
        self.reading.assert_not_called()

    def test_another_learner_cannot_confirm_or_read_a_notebook(self):
        self.assertEqual(self.call(learner_id=43).status_code, 404)
        self.reading.assert_not_called()

    def test_staff_and_admin_previews_cannot_read_or_write_private_notes(self):
        for role, subject_type in (('staff', 'staff'), ('admin', 'staff')):
            self.account = _account(role=role, subject_type=subject_type, subject_id=42)
            for method in ('get', 'put'):
                response = self.call(method, body={'documentVersion': VERSION, 'revision': 0, 'notes': []})
                self.assertEqual(response.status_code, 403, (role, method))
                self.assertEqual(json.loads(response.content)['code'], 'read_only_learner_view')
        self.reading.assert_not_called()

    def test_unassigned_or_non_reading_component_is_not_found(self):
        self.reading.return_value = None
        self.assertEqual(self.call().status_code, 404)
        self.assertEqual(self.call('put', body={'documentVersion': VERSION, 'revision': 0, 'notes': []}).status_code, 404)

    def test_write_requires_the_learning_page_header(self):
        response = self.call('put', body={'documentVersion': VERSION, 'revision': 0, 'notes': []}, xhr=False)
        self.assertEqual(response.status_code, 403)
        self.reading.assert_not_called()

    def test_stale_document_version_is_refused_without_writing(self):
        response = self.call('put', body={'documentVersion': 'a' * 64, 'revision': 1, 'notes': []})
        self.assertEqual(response.status_code, 409)
        payload = json.loads(response.content)
        self.assertEqual(payload['code'], 'document_version_changed')
        self.assertEqual(payload['documentVersion'], VERSION)

    def test_unversioned_files_cannot_read_or_overwrite_the_old_text_notebook(self):
        for reading in (
            {'contentHtml': None, 'resourceUrl': '/unchanged.pdf'},
            {'contentHtml': CONTENT, 'files': [{'url': '/unchanged.pdf', 'size': 100}]},
            {'contentHtml': '<iframe src="/unchanged.pdf"></iframe>'},
            {'contentHtml': None},
        ):
            self.reading.return_value = reading
            for method in ('get', 'put'):
                response = self.call(method, body={'documentVersion': VERSION, 'revision': 1, 'notes': []})
                self.assertEqual(response.status_code, 409)
                self.assertEqual(json.loads(response.content)['code'], 'document_version_unsupported')

    def test_malformed_requests_are_rejected_before_the_database(self):
        for body in ({'revision': 0, 'notes': []},
                     {'documentVersion': VERSION, 'notes': []},
                     {'documentVersion': VERSION, 'revision': -1, 'notes': []},
                     {'documentVersion': VERSION, 'revision': True, 'notes': []}):
            self.assertEqual(self.call('put', body=body).status_code, 400, body)

    def test_unsupported_method_is_refused(self):
        request = RequestFactory().delete(f'/learner_api/reading-workspaces/apprenticeship/42/{COMPONENT}/')
        response = workspaces.reading_workspace(request, kind='apprenticeship', pk=42, component_id=COMPONENT)
        self.assertEqual(response.status_code, 405)


class ReadingWorkspaceContractTests(SimpleTestCase):
    def test_document_version_matches_the_table_constraint_and_tracks_content(self):
        self.assertRegex(VERSION, r'^[0-9a-f]{64}$')
        self.assertEqual(VERSION, workspaces.document_version(CONTENT + '\n'))
        self.assertNotEqual(VERSION, workspaces.document_version('<p>Revised reading.</p>'))
        self.assertRegex(workspaces.document_version(None), r'^[0-9a-f]{64}$')

    def test_notes_keep_server_timestamps_and_only_move_on_change(self):
        existing = [{'id': 'n1', 'text': 'Keep', 'createdAt': '2026-01-01T00:00:00Z', 'updatedAt': '2026-01-02T00:00:00Z'},
                    {'id': 'n2', 'text': 'Old', 'createdAt': '2026-01-01T00:00:00Z', 'updatedAt': '2026-01-02T00:00:00Z'}]
        submitted = [{'id': 'n1', 'text': 'Keep', 'createdAt': '1999-01-01T00:00:00Z', 'updatedAt': '1999-01-01T00:00:00Z'},
                     {'id': 'n2', 'text': 'Edited', 'passage': 'A selected passage'},
                     {'id': 'n3', 'text': '  New note  '}]
        notes = workspaces.normalise_notes(submitted, existing)
        self.assertEqual(notes[0], existing[0])
        self.assertEqual(notes[1]['createdAt'], '2026-01-01T00:00:00Z')
        self.assertNotEqual(notes[1]['updatedAt'], '2026-01-02T00:00:00Z')
        self.assertEqual(notes[1]['passage'], 'A selected passage')
        self.assertEqual(notes[2]['text'], 'New note')
        self.assertNotIn('passage', notes[2])

    def test_invalid_notes_are_refused(self):
        invalid = [
            'not a list',
            [{'id': 'bad id!', 'text': 'x'}],
            [{'id': 'n1', 'text': 'x'}, {'id': 'n1', 'text': 'y'}],
            [{'id': 'n1', 'text': '   '}],
            [{'id': 'n1', 'text': 'x' * (workspaces.MAX_NOTE_TEXT + 1)}],
            [{'id': 'n1', 'text': 'x', 'passage': 'p' * (workspaces.MAX_PASSAGE_TEXT + 1)}],
            [{'id': f'n{i}', 'text': 'x'} for i in range(workspaces.MAX_NOTES + 1)],
            ['not an object'],
        ]
        for notes in invalid:
            with self.assertRaises(workspaces.NotebookValidationError, msg=repr(notes)[:60]):
                workspaces.normalise_notes(notes, [])

    def test_note_colour_and_exact_anchor_round_trip_and_older_clients_preserve_them(self):
        anchor = dict(surface='pdf:0:2', start=4, end=11, prefix='The ', suffix=' continues')
        submitted = dict(id='n1', text='Takeaway', passage='passage', colour='green', anchor=anchor)
        saved = workspaces.normalise_notes([submitted], [])[0]
        self.assertEqual(saved['anchor'], anchor)
        self.assertEqual(saved['colour'], 'green')
        self.assertEqual(workspaces.normalise_notes([dict(id='n1', text='Takeaway', passage='passage')], [saved]), [saved])
        changed = workspaces.normalise_notes([{**submitted, 'colour': 'pink'}], [{**saved, 'updatedAt': 'old'}])[0]
        self.assertEqual(changed['colour'], 'pink')
        self.assertEqual(changed['createdAt'], saved['createdAt'])
        self.assertNotEqual(changed['updatedAt'], 'old')
        moved = workspaces.normalise_notes([dict(id='n1', text='Takeaway', passage='Different quote')], [saved])[0]
        self.assertNotIn('anchor', moved)

    def test_invalid_annotation_metadata_is_rejected(self):
        anchor = dict(surface='text:0', start=0, end=7, prefix='', suffix='')
        for extra in ({'colour': 'red'}, {'colour': '<script>'}, {'anchor': []},
                      *({'anchor': {**anchor, **bad}} for bad in (
                          {'start': True}, {'start': -1}, {'end': 0}, {'end': 10_000_001},
                          {'surface': 'pdf:0:0'}, {'prefix': 'x' * 49}, {'suffix': None}))):
            with self.assertRaises(workspaces.NotebookValidationError):
                workspaces.normalise_notes([dict(id='n1', text='Note', passage='passage', **extra)], [])
