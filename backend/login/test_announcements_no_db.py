import json
from types import SimpleNamespace
from unittest.mock import patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase

from . import announcements


class ActiveAnnouncementsTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get('/login_api/announcements/')

    def test_removed_table_returns_the_existing_empty_success_contract(self):
        with patch.object(announcements, '_table_present', return_value=False), \
             patch.object(announcements.Announcement.objects, 'filter') as query:
            response = announcements.active(self.request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'announcements': []})
        query.assert_not_called()

    def test_real_database_failure_remains_visible_as_503(self):
        with patch.object(announcements, '_table_present', return_value=True), \
             patch.object(announcements.Announcement.objects, 'filter',
                          side_effect=DatabaseError('synthetic unavailable')):
            response = announcements.active(self.request)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(json.loads(response.content), {'error': 'Announcements are unavailable.'})

    def test_present_table_preserves_public_response_fields(self):
        row = SimpleNamespace(id=4, message='Synthetic notice', background_color='#123456',
                              starts_at=None, ends_at=None)
        ordered = [row]
        with patch.object(announcements, '_table_present', return_value=True), \
             patch.object(announcements.Announcement.objects, 'filter') as query, \
             patch.object(announcements, '_iso', side_effect=lambda value: value):
            query.return_value.only.return_value.order_by.return_value = ordered
            response = announcements.active(self.request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'announcements': [{
            'id': 4, 'message': 'Synthetic notice', 'backgroundColor': '#123456',
            'startsAt': None, 'endsAt': None,
        }]})

