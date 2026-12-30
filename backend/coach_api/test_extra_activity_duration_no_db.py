"""Coach approval regression with mocked transport and transaction boundaries."""
from contextlib import nullcontext
from datetime import date, datetime, timezone
from decimal import Decimal
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase
from .caseload.api import extra_activities as extras


class CoachExtraDurationTests(SimpleTestCase):
    def test_default_approval_keeps_exact_historical_minutes_in_write_and_history(self):
        for hours in ('7.47', '54.589999999999996'):
            with self.subTest(hours=hours):
                minutes = Decimal(hours) * 60
                row = {'id': 'synthetic-extra', 'learner_id': 50, 'enrolment_id': 70,
                       'learner_kind': 'commercial', 'status': 'pending', 'requested_minutes': minutes,
                       'approved_minutes': None, 'progress_entry_id': None,
                       'source_reflection_id': 'synthetic-submission',
                       'reflection_payload': {'id': 'synthetic-submission', 'actual_time_hours': hours}}
                saved = {**row, 'status': 'approved', 'approved_minutes': minutes}
                cursor = MagicMock()
                cursor.description = [(key,) for key in saved]
                cursor.fetchone.return_value = tuple(saved.values())
                connection = MagicMock()
                connection.cursor.return_value.__enter__.return_value = cursor
                request = RequestFactory().patch('/', json.dumps({'decision': 'accepted', 'feedback': 'Reviewed source evidence.'}), content_type='application/json')
                request.coach_email = 'coach@example.test'
                request.coach_staff = SimpleNamespace(username='Synthetic Coach', email=request.coach_email)
                with patch.object(extras, 'connections', {'enrolment': connection}), \
                     patch.object(extras.transaction, 'atomic', return_value=nullcontext()), \
                     patch.object(extras, '_owned_activity', return_value=row), \
                     patch.object(extras, 'is_coach_view_as', return_value=False), \
                     patch('learner_api.canonical_learning.require_profile', return_value={'id': 50}), \
                     patch('learner_api.extra_activity_progress.sync_locked_activity', return_value={'progress_entry_id': 100}) as sync:
                    response = unwrap(extras.activity_detail)(request, row['id'])
                self.assertEqual(response.status_code, 200)
                parameters = cursor.execute.call_args.args[1]
                self.assertEqual(parameters[1], minutes)
                self.assertEqual(Decimal(json.loads(parameters[5])[0]['approved_minutes']), minutes)
                self.assertEqual(sync.call_args.args[1]['approved_minutes'], minutes)
