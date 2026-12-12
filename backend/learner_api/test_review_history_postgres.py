"""Actual-model T1 regressions; run via scripts/test_review_history_postgres.py.

Only authentication is substituted. Source/profile resolution, imported SQL,
ORM link lookup, permissions and serialization execute against PostgreSQL.
"""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.db import connection, connections
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from coach_api.models import ImportedReviewInstance
from learner_api.models import EnrolmentUser, LearnerProfile, PlacementCoach
from learner_api.review_history import learner_review_history


class ReviewHistoryPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        port = getattr(settings, 'T1_ISOLATED_POSTGRES_PORT', None)
        if not port:
            raise RuntimeError('Use the verified disposable T1 PostgreSQL runner')
        for alias in connections:
            database = connections[alias].settings_dict
            assert database['HOST'] == '127.0.0.1' and int(database['PORT']) == port
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_namespace WHERE nspname IN "
                           "('Learner', 'Coach', 'enrolment', 'curriculum')")
            assert cursor.fetchone()[0] == 0, 'Fixture requires a fresh empty cluster'
            for schema in ('Learner', 'Coach', 'enrolment', 'curriculum'):
                cursor.execute(f'CREATE SCHEMA "{schema}"')
            # Read fixtures derive column names/types from the current real
            # models. Unrelated write constraints/defaults are deliberately not
            # installed; this suite never saves a model or runs a migration.
            quote = connection.ops.quote_name
            for model in (PlacementCoach, EnrolmentUser, LearnerProfile, ImportedReviewInstance):
                columns = [f'{quote(field.column)} {field.db_type(connection)}'
                           + (' PRIMARY KEY' if field.primary_key else '')
                           for field in model._meta.local_concrete_fields
                           if field.column and field.db_type(connection)]
                cursor.execute(f'CREATE TABLE {quote(model._meta.db_table)} ({", ".join(columns)})')
            cursor.execute('''CREATE TABLE "Learner".reviews (
                id bigint PRIMARY KEY, learner_id bigint, aptem_review_id text,
                review_name text, review_type text, reviewer_name text, learner_name text,
                planned_scheduled_date timestamp, completed_date timestamp, status text,
                review_data jsonb, extraction_status text, last_error text)''')
            cursor.execute('''CREATE TABLE "Learner".review_sections (
                id bigint PRIMARY KEY, review_id bigint, section_name text,
                section_order integer, fields_json jsonb, tables_json jsonb, raw_text text)''')
            cursor.execute('''INSERT INTO enrolment."Created_users" (id, "Email", aptem_id)
                VALUES (101, 'one@example.invalid', '501'),
                       (102, 'two@example.invalid', '502'),
                       (103, 'native@example.invalid', NULL),
                       (104, 'empty@example.invalid', '504')''')
            # Profile 101 belongs to enrolment 102: using URL id 101 as a
            # canonical id would expose another learner's review and link.
            cursor.execute('''INSERT INTO "Learner".learners
                (id, enrolment_id, email, full_name, aptem_id) VALUES
                (248, 101, 'one@example.invalid', 'Synthetic One', 501),
                (101, 102, 'two@example.invalid', 'Synthetic Two', 502),
                (249, 103, 'native@example.invalid', 'Synthetic Native', NULL),
                (250, 104, 'empty@example.invalid', 'Synthetic Empty', 504)''')
            rows = [
                (11, 248, 'Progress Review', '2026-10-01 10:00', '501'),
                (12, 248, 'Progress Review (+ Skills Radar)', '2026-11-01 10:00', '501'),
                (13, 248, 'Gateway Review', '2026-12-01 10:00', '501'),
                (14, 248, 'Monthly Coaching Meeting', '2026-10-02 10:00', '501'),
                (15, 248, 'Monthly Coaching', '2026-11-02 10:00', '501'),
                (16, 248, 'MCM', '2026-12-02 10:00', '501'),
                (17, 248, 'Progress Review', '2026-11-01 10:00', '501'),
                (18, 248, 'Progress Review', '2026-11-01 11:00', '501'),
                (19, 248, 'Progress Review', '2027-01-01 10:00', '999'),
                (20, 101, 'Progress Review', '2027-02-01 10:00', '502'),
                (21, 101, 'Monthly Coaching Meeting', '2027-02-01 10:00', '502'),
                (22, 249, 'Monthly Coaching Meeting', '2027-02-01 10:00', ''),
                (23, 248, 'Progress Review', '2026-01-01 10:00', ''),
            ]
            for review_id, owner, kind, planned, aptem_id in rows:
                cursor.execute('''INSERT INTO "Learner".reviews
                    (id, learner_id, aptem_review_id, review_name, review_type,
                     reviewer_name, learner_name, planned_scheduled_date, completed_date,
                     status, review_data, extraction_status)
                    VALUES (%s,%s,%s,%s,%s,'Synthetic Coach','Synthetic Learner',%s,
                            NULL,'Completed',%s::jsonb,'complete')''',
                    [review_id, owner, f'A-{review_id}', kind, kind, planned,
                     json.dumps({'aptem_learner_id': aptem_id})])
            cursor.execute('''UPDATE "Learner".reviews SET completed_date='2026-12-03'
                              WHERE id=11''')
            cursor.execute('''INSERT INTO "Learner".review_sections VALUES
                (31,11,'Summary',2,'[{"label":"Answer","value":"Historical answer"}]','[]','Original text'),
                (30,11,'Introduction',1,'[]','[]','First section')''')
            for row_id, profile_id, review_id, key in (
                (1, 248, 11, 'saved-progress'), (2, 248, 14, 'saved-mcm'),
                (3, 101, 12, 'foreign-progress'), (4, 101, 15, 'foreign-mcm'),
                (5, 248, 999, 'different-source'),
            ):
                cursor.execute('''INSERT INTO "Coach".coach_imported_review_instance
                    (id, learner_id, source_review_id, event_key) VALUES (%s,%s,%s,%s)''',
                    [row_id, profile_id, review_id, key])

    def load(self, category, *, kind='commercial', pk=101, account='self', method='get'):
        if account == 'self':
            account = SimpleNamespace(role='learner', subject_id=pk)
        request = getattr(RequestFactory(), method)(
            f'/learner_api/review-history/{kind}/{pk}/', {'category': category})
        with patch('login.permissions._auth_gate_enabled', return_value=True), \
                patch('login.permissions.authenticate_request', return_value=account):
            return learner_review_history(request, kind=kind, pk=pk)

    def assert_history(self, category, expected):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind, category=category), \
                    CaptureQueriesContext(connection) as queries, \
                    CaptureQueriesContext(connections['enrolment']) as profile_queries:
                response = self.load(category, kind=kind)
                self.assertEqual(response.status_code, 200)
                body = json.loads(response.content)
                self.assertEqual(set(body), {'learnerId', 'category', 'reviews'})
                self.assertEqual((body['learnerId'], body['category']), (248, category))
                self.assertEqual([int(row['id']) for row in body['reviews']], expected)
                for row in body['reviews']:
                    self.assertEqual(row['lmsEventKey'], {11: 'saved-progress', 14: 'saved-mcm'}.get(int(row['id'])))
                    self.assertEqual(row['status'], 'completed')
                    self.assertEqual(row['aptemReviewId'], 'A-' + row['id'])
                sql = [query['sql'] for query in queries]
                self.assertTrue(any('coach_imported_review_instance' in query for query in sql))
                self.assertTrue(all(query['sql'].lstrip().upper().startswith('SELECT')
                                    for query in [*queries, *profile_queries]))
                if 11 in expected:
                    review = next(row for row in body['reviews'] if row['id'] == '11')
                    self.assertEqual(review['plannedDate'], '2026-10-01')
                    self.assertEqual(review['completedDate'], '2026-12-03')
                    self.assertEqual([section['id'] for section in review['sections']], [30, 31])
                    self.assertEqual(review['sections'][1]['fields'][0]['value'], 'Historical answer')

    def test_reviews_keep_all_non_mcm_templates_and_completed_date_order(self):
        self.assert_history('reviews', [11, 13, 18, 17, 12, 23])

    def test_progress_reviews_keep_both_templates_and_time_id_tie_breaks(self):
        self.assert_history('progress-review', [11, 18, 17, 12, 23])

    def test_monthly_coaching_keeps_all_three_labels(self):
        self.assert_history('monthly-coaching', [16, 15, 14])

    def test_actual_model_and_resolver_use_canonical_profile_namespace(self):
        from coach_api.review_sources import review_profile_for_source
        source = EnrolmentUser.all_learners.get(pk=101)
        profile = review_profile_for_source(source)
        self.assertIsInstance(profile, LearnerProfile)
        self.assertEqual((source.pk, profile.pk, profile.enrolment_id), (101, 248, 101))
        field = ImportedReviewInstance._meta.get_field('learner_profile_id')
        self.assertEqual(field.column, 'learner_id')
        self.assertNotIn('learner_id', {field.name for field in ImportedReviewInstance._meta.fields})
        self.assertEqual(list(ImportedReviewInstance.objects.filter(
            learner_profile_id=profile.pk, source_review_id=11,
        ).values_list('event_key', flat=True)), ['saved-progress'])

    def test_other_learners_and_unauthorized_roles_are_denied_in_every_category(self):
        for category in ('reviews', 'progress-review', 'monthly-coaching'):
            for kind in ('commercial', 'apprenticeship'):
                for account, status in (
                    (None, 401), (SimpleNamespace(role='employer'), 403),
                    (SimpleNamespace(role='learner', subject_id=102), 404),
                ):
                    with self.subTest(category=category, kind=kind, status=status):
                        self.assertEqual(self.load(category, kind=kind, account=account).status_code, status)

    def test_staff_and_admin_retain_access_in_every_category(self):
        for category in ('reviews', 'progress-review', 'monthly-coaching'):
            for role in ('staff', 'admin'):
                with self.subTest(category=category, role=role):
                    response = self.load(category, account=SimpleNamespace(role=role))
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(json.loads(response.content)['learnerId'], 248)

    def test_empty_and_native_histories_preserve_the_contract(self):
        for category in ('reviews', 'progress-review', 'monthly-coaching'):
            for pk, profile_id in ((103, None), (104, 250)):
                with self.subTest(category=category, pk=pk):
                    response = self.load(category, pk=pk)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(json.loads(response.content), {
                        'learnerId': profile_id, 'category': category, 'reviews': [],
                    })

    def test_invalid_category_missing_source_and_http_method_still_rejected(self):
        self.assertEqual(self.load('invalid').status_code, 400)
        self.assertEqual(self.load('reviews', kind='unknown').status_code, 404)
        self.assertEqual(self.load('reviews', pk=999).status_code, 404)
        self.assertEqual(self.load('reviews', method='post').status_code, 405)
