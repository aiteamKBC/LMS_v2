"""The visible Coach page bounds calendar reads without weakening access."""
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from .views import coach_directory_calendar


EMAILS = [f'coach{number:02}@example.invalid' for number in range(1, 23)]


class CalendarPaginationTests(SimpleTestCase):
    def request(self, selected=None, *, access='super-admin'):
        query = {'start': '2026-12-07', 'end': '2026-12-11'}
        if selected is not None:
            query['coach'] = selected
        request = RequestFactory().get('/coach_api/coaches/calendar', query)
        directory = [SimpleNamespace(email=email, username='Synthetic coach') for email in EMAILS]
        def calendars(names, profiles, **kwargs):
            return {email: {'events': [{'eventKey': f'event-{EMAILS.index(email)}'}],
                            'reviewGenerationIssues': []} for email in names}
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
             patch('login.permissions._accesses_of', return_value={access}), \
             patch('coach_api.identities.coach_identities', return_value=directory) as identities, \
             patch('coach_api.services.dashboard.current.load_profiles', return_value=[]) as profiles, \
             patch('coach_api.services.dashboard.calendar.calendars', side_effect=calendars) as read:
            response = coach_directory_calendar(request)
        return response, identities, profiles, read

    def test_each_page_reads_only_its_ten_or_remaining_coaches(self):
        for selected in (EMAILS[:10], EMAILS[10:20], EMAILS[20:]):
            with self.subTest(page_size=len(selected)):
                response, _, profiles, read = self.request(selected)
                self.assertEqual(response.status_code, 200)
                self.assertEqual([row['email'] for row in json.loads(response.content)['calendars']], selected)
                profiles.assert_called_once_with(set(selected), plans=False)
                self.assertEqual(set(read.call_args.args[0]), set(selected))
                self.assertEqual(read.call_args.kwargs, {'start': date(2026, 12, 7), 'end': date(2026, 12, 11), 'bounded_imports': True})

    def test_selection_is_normalized_and_duplicates_never_duplicate_events(self):
        response, _, profiles, _ = self.request([f' {EMAILS[0].upper()} ', EMAILS[0]])
        self.assertEqual(response.status_code, 200)
        profiles.assert_called_once_with({EMAILS[0]}, plans=False)
        self.assertEqual(len(json.loads(response.content)['calendars']), 1)

    def test_unknown_or_unavailable_coach_rejects_entire_selection_before_caseload_read(self):
        response, _, profiles, read = self.request([EMAILS[0], 'unknown@example.invalid'])
        self.assertEqual(response.status_code, 403)
        profiles.assert_not_called()
        read.assert_not_called()

    def test_oversized_and_empty_parameters_do_not_read_the_directory(self):
        for selected in (EMAILS[:11], [''], ['  '], ['a' * 321]):
            with self.subTest(count=len(selected)):
                response, identities, profiles, read = self.request(selected)
                self.assertEqual(response.status_code, 400)
                identities.assert_not_called()
                profiles.assert_not_called()
                read.assert_not_called()

    def test_no_selection_retains_existing_unpaged_api_contract(self):
        response, _, profiles, _ = self.request()
        self.assertEqual(response.status_code, 200)
        profiles.assert_called_once_with(set(EMAILS), plans=False)
        self.assertEqual(len(json.loads(response.content)['calendars']), 22)

    def test_client_selection_cannot_grant_a_non_admin_access(self):
        for access in ('coach', 'tutor', 'curriculum', 'learner'):
            with self.subTest(access=access):
                response, identities, profiles, read = self.request(EMAILS[:10], access=access)
                self.assertEqual(response.status_code, 403)
                identities.assert_not_called()
                profiles.assert_not_called()
                read.assert_not_called()
