"""First-session date writes on actual models in verified disposable PostgreSQL."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.db import connections, transaction, IntegrityError
from django.test import TestCase
from system_audit import writes

from . import first_session, calendar
from .models import EnrolmentUser, LearnerProfile, PlacementProgramme
from .tests_training_plan_writes_postgres import _require_guarded_postgres


class FirstSessionDatePostgresTests(TestCase):
    databases = {'default', 'enrolment'}

    def setUp(self):
        _require_guarded_postgres()
        self.db = connections['default']
        self.enterContext(patch.object(connections._connections, 'enrolment', self.db))
        with self.db.cursor() as cursor:
            # Provision existing unmapped columns before inserting FK fixtures.
            cursor.execute('ALTER TABLE enrolment."Created_users" ADD COLUMN IF NOT EXISTS "First_session_booked" boolean, ADD COLUMN IF NOT EXISTS "First_session_booked_at" timestamptz')
        self.programme = PlacementProgramme.objects.create(programme_id='DATE-TEST', name='Date fixture')
        self.source = self.source_row(701)
        self.other_source = self.source_row(702)
        self.profile = LearnerProfile.objects.create(id=101, enrolment_id=701,
            full_name='Synthetic learner', email='changed@example.invalid',
            learner_type='commercial', lifecycle_status='active', programme_id='DATE-TEST',
            learner_start_date=date(2026, 9, 1), learner_end_date=date(2027, 9, 1))
        self.other = LearnerProfile.objects.create(id=102, enrolment_id=702,
            full_name='Other learner', email=self.source.email, learner_type='commercial',
            lifecycle_status='active', programme_id='DATE-TEST',
            learner_start_date=date(2026, 9, 1), learner_end_date=date(2027, 9, 1))
        self.graph = self.enterContext(patch('coach_api.views.microsoft_graph_request',
            side_effect=AssertionError('Date-only writes must not contact Graph')))

    def source_row(self, pk):
        values = dict(id=pk, uuid=uuid4(), username='Synthetic learner',
            email=f'source-{pk}@example.invalid', learner_type='commercial',
            programme_status='Delivery', programme_id='DATE-TEST', aptem_id='',
            learner_start_date=date(2026, 9, 1), learner_end_date=date(2027, 9, 1), free_courses='[]')
        with self.db.cursor() as cursor:
            columns = ','.join(self.db.ops.quote_name(EnrolmentUser._meta.get_field(k).column) for k in values)
            cursor.execute(f'INSERT INTO enrolment."Created_users" ({columns}) VALUES ({",".join(["%s"] * len(values))})', list(values.values()))
        return EnrolmentUser.all_learners.only(*values).get(pk=pk)

    def dates(self, pk):
        return EnrolmentUser.all_learners.filter(pk=pk).values_list(
            'learner_start_date', 'learner_end_date', 'programme_status', 'email').get()

    def assert_saved(self, expected):
        self.assertEqual(self.dates(701), (expected, date(2027, 9, 1), 'Delivery', self.source.email))
        self.profile.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual((self.profile.learner_start_date, self.profile.learner_end_date),
                         (expected, date(2027, 9, 1)))
        self.assertEqual((self.profile.pk, self.profile.enrolment_id, self.profile.email),
                         (101, 701, 'changed@example.invalid'))
        self.assertEqual(self.other.learner_start_date, date(2026, 9, 1))
        self.assertEqual(self.dates(702)[0], date(2026, 9, 1))
        self.graph.assert_not_called()

    def test_date_only_write_uses_exact_enrolment_bridge_and_preserves_other_fields(self):
        with patch.object(writes, 'record_table_rows', wraps=writes.record_table_rows) as audit:
            result = first_session.record_start_date_only(self.source, date(2026, 12, 21))
        saves = [call for call in audit.call_args_list
                 if call.args[0] == EnrolmentUser._meta.db_table]
        self.assertEqual(len(saves), 1)
        self.assertEqual(saves[0].kwargs['before_rows'][0]['learner_start_date'], date(2026, 9, 1))
        self.assertEqual(saves[0].args[1][0]['learner_start_date'], date(2026, 12, 21))
        self.assertEqual(result['scheduledDate'], '2026-12-21')
        self.assertTrue(result['startDateRecorded'])
        self.assertFalse(result['booked'])
        self.assert_saved(date(2026, 12, 21))
        with self.db.cursor() as cursor:
            cursor.execute('SELECT "First_session_booked", "First_session_booked_at" FROM enrolment."Created_users" WHERE id=701')
            self.assertEqual(cursor.fetchone(), (False, None))

    def test_repeated_date_only_import_is_idempotent(self):
        for _ in range(2):
            first_session.record_start_date_only(self.source, date(2026, 12, 21))
        self.assert_saved(date(2026, 12, 21))
        self.assertEqual(LearnerProfile.objects.filter(enrolment_id=701).count(), 1)

    def test_outer_import_failure_rolls_back_source_profile_and_booking_flag(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                first_session.record_start_date_only(self.source, date(2026, 12, 21))
                raise IntegrityError('Synthetic later import failure')
        self.assert_saved(date(2026, 9, 1))
        with self.db.cursor() as cursor:
            cursor.execute('SELECT "First_session_booked" FROM enrolment."Created_users" WHERE id=701')
            self.assertIsNone(cursor.fetchone()[0])

    def test_profile_write_failure_rolls_back_the_source_date(self):
        original_save = LearnerProfile.save
        def fail(profile, *args, **kwargs):
            if profile.pk == 101:
                raise IntegrityError('Synthetic profile write failure')
            return original_save(profile, *args, **kwargs)
        with patch.object(LearnerProfile, 'save', fail), self.assertLogs('learner_api.first_session', level='ERROR'):
            first_session.record_start_date_only(self.source, date(2026, 12, 21))
        self.assert_saved(date(2026, 9, 1))

    def test_imported_historical_learner_is_left_unchanged(self):
        self.source.aptem_id = '12345'
        result = first_session.record_start_date_only(self.source, date(2026, 12, 21))
        self.assertEqual(result['skipped'], 'aptem')
        self.assert_saved(date(2026, 9, 1))

    def test_calendar_first_session_helper_uses_the_same_mapping_contract(self):
        manager = EnrolmentUser.all_learners.only('id', 'email', 'learner_start_date', 'learner_end_date')
        with patch.dict(calendar.SOURCE_MODELS, {'commercial': SimpleNamespace(all_learners=manager)}):
            calendar._follow_first_session_start_date('commercial', 701,
                SimpleNamespace(event_type='first-session'), date(2026, 12, 22))
        self.assert_saved(date(2026, 12, 22))
