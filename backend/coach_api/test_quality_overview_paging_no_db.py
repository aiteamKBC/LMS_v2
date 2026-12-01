"""Synthetic overview paging checks; no application database or external service."""
from contextlib import contextmanager
from datetime import datetime, timezone
from inspect import unwrap
import json
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from .quality_review_api import reviews
from .quality_review_store import list_reviews


class QualityOverviewPagingTests(SimpleTestCase):
    def setUp(self):
        self.view = unwrap(reviews)
        self.url = '/coach_api/coaching-recordings/quality/reviews?start=2026-11-01&end=2026-11-30&timeZone=Africa/Cairo'

    def test_overview_skips_repeated_coach_directory_and_requests_large_page(self):
        with patch('coach_api.quality_review_api.store.list_reviews', return_value=([], None)) as listing, \
                patch('coach_api.quality_review_api._coaches') as coaches:
            response = self.view(RequestFactory().get(self.url + '&overview=1'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['coaches'], [])
        self.assertEqual(listing.call_args.kwargs['page_size'], 200)
        coaches.assert_not_called()

    def test_normal_saved_reviews_keep_directory_and_page_size(self):
        with patch('coach_api.quality_review_api.store.list_reviews', return_value=([], None)) as listing, \
                patch('coach_api.quality_review_api._coaches', return_value=[{'email': 'coach@example.invalid', 'name': 'Coach'}]) as coaches:
            response = self.view(RequestFactory().get(self.url))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(json.loads(response.content)['coaches']), 1)
        self.assertNotIn('page_size', listing.call_args.kwargs)
        coaches.assert_called_once()

    def test_store_overview_page_has_stable_next_offset(self):
        class Connection:
            def execute(self, statement, params):
                self.params = params
                return self

            def fetchall(self):
                return [{'id': index} for index in range(201)]

        @contextmanager
        def connected():
            yield connection

        connection = Connection()
        with patch('coach_api.quality_review_store.connect', side_effect=connected):
            rows, offset = list_reviews(datetime(2026, 11, 1, tzinfo=timezone.utc),
                                        datetime(2026, 12, 1, tzinfo=timezone.utc), page_size=200)
        self.assertEqual(len(rows), 200)
        self.assertEqual(offset, 200)
        self.assertEqual(connection.params[-2:], [201, 0])
