"""Who may add notes and attachments to a Quality ticket; storage is mocked, no external calls."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase

from learner_api import support_tickets as support
from learner_api.constants import ACCESS_CURRICULUM

from . import quality_review_tickets as tickets
from .quality_review_tickets import PRIVATE_KEY, can_write

REVIEW = str(uuid4())
TICKET = str(uuid4())
ASSIGNEE = SimpleNamespace(pk=7, role='staff', display_name='Synthetic Assignee', email='assignee@example.invalid')
OTHER = SimpleNamespace(pk=8, role='staff', display_name='Synthetic Staff', email='staff@example.invalid')
ADMIN = SimpleNamespace(pk=9, role='admin', display_name='Synthetic Admin', email='admin@example.invalid')
PORTAL = {TICKET: {'publicId': 'KBC-1', 'status': 'Open', 'updatedAt': '2026-12-06T10:00:00Z', 'pending': None}}


def _row(assigned=7, files=None):
    private = {'assignedAccountId': assigned, 'notes': [], 'requests': {}}
    if files is not None:
        private['files'] = files
    return {'review_id': REVIEW, 'ticket_id': TICKET, 'state': 'synced', 'attempts': 1, 'error': '',
            'review_scope': 'coaching', 'review_status': 'completed', 'has_red': True, 'has_concern': True,
            'ticket_data': {'id': TICKET, 'qualityReviewId': REVIEW, 'qualityStorage': 'quality_review',
                            'assignedTeam': 'Quality Team', 'assignedTo': 'Synthetic Assignee',
                            'status': 'open', 'lastUpdate': '2026-12-06T09:00:00Z', PRIVATE_KEY: private}}


class CanWriteTests(SimpleTestCase):
    def test_only_the_assignee_or_an_admin_may_write(self):
        self.assertTrue(can_write(ASSIGNEE, 7))
        self.assertTrue(can_write(ADMIN, 7))
        self.assertTrue(can_write(ADMIN, None))
        self.assertFalse(can_write(OTHER, 7))
        self.assertFalse(can_write(OTHER, None))
        self.assertFalse(can_write(None, 7))


class TicketNoteTests(SimpleTestCase):
    def test_a_note_from_someone_who_is_not_assigned_is_refused(self):
        body = {'action': 'note', 'body': 'Followed up', 'requestId': str(uuid4()), 'expectedVersion': 'a' * 64}
        with patch.object(tickets, 'connect', return_value=nullcontext(object())), \
                patch.object(tickets, '_job', return_value=_row()), \
                patch.object(tickets, '_save') as save:
            with self.assertRaises(support.TicketError) as raised:
                tickets._update(REVIEW, body, OTHER)
        self.assertEqual(raised.exception.status, 403)
        save.assert_not_called()


class TicketFileTests(SimpleTestCase):
    def _post(self, actor, row):
        request = RequestFactory().post(f'/coach_api/coaching-recordings/quality/tickets/{REVIEW}/files',
                                        {'file': SimpleUploadedFile('evidence.pdf', b'%PDF-synthetic')})
        request._dont_enforce_csrf_checks = True
        saved = {'id': 'file-1', 'section': 'ticket', 'filename': 'evidence.pdf', 'size': 14,
                 'contentType': 'application/octet-stream', 'hasPreview': False}
        with patch('login.permissions.authenticate_request', return_value=actor), \
                patch('login.permissions._accesses_of', return_value={ACCESS_CURRICULUM}), \
                patch.object(tickets, 'authenticate_request', return_value=actor), \
                patch.object(tickets, 'connect', return_value=nullcontext(object())), \
                patch.object(tickets, '_job', return_value=row), \
                patch.object(tickets, '_portal_rows', return_value=PORTAL), \
                patch.object(tickets, 'save_evidence', return_value=saved) as store, \
                patch.object(tickets, '_save') as save:
            response = tickets.files(request, REVIEW)
        return response, store, save

    def test_the_assignee_attaches_a_file_to_the_ticket(self):
        row = _row()
        response, store, save = self._post(ASSIGNEE, row)
        self.assertEqual(response.status_code, 201)
        payload = json.loads(response.content)
        self.assertEqual(payload['ticket']['filesCount'], 1)
        self.assertEqual(payload['ticket']['files'][0]['filename'], 'evidence.pdf')
        self.assertEqual(payload['ticket']['files'][0]['author'], 'Synthetic Assignee')
        self.assertEqual(store.call_args.args[1], 'ticket')
        save.assert_called_once()
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_sending_the_same_file_again_does_not_add_it_twice(self):
        row = _row(files=[{'id': 'file-1', 'filename': 'evidence.pdf', 'size': 14,
                           'author': 'Synthetic Assignee', 'createdAt': '2026-12-06T09:30:00Z'}])
        response, _, save = self._post(ASSIGNEE, row)
        self.assertEqual(json.loads(response.content)['ticket']['filesCount'], 1)
        save.assert_not_called()

    def test_an_admin_may_attach_when_covering(self):
        response, store, _ = self._post(ADMIN, _row())
        self.assertEqual(response.status_code, 201)
        store.assert_called_once()

    def test_staff_who_are_not_assigned_cannot_attach_and_nothing_is_stored(self):
        response, store, save = self._post(OTHER, _row())
        self.assertEqual(response.status_code, 403)
        store.assert_not_called()
        save.assert_not_called()

    def test_an_unassigned_ticket_refuses_staff_uploads(self):
        response, store, _ = self._post(ASSIGNEE, _row(assigned=None))
        self.assertEqual(response.status_code, 403)
        store.assert_not_called()
