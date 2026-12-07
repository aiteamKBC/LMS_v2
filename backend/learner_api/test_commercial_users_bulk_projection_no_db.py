"""Finding 18b: exact Commercial Users projection without nested ORM fan-out."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from . import views


class Cursor:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.calls.append((' '.join(sql.split()), params))
        self.rows = self.answers.pop(0)

    def fetchall(self):
        return list(self.rows)


class CommercialUsersBulkProjectionTests(SimpleTestCase):
    def test_directory_still_rejects_learner_sessions(self):
        request = RequestFactory().get('/learner_api/commercial-users/')
        learner = SimpleNamespace(role='learner', subject_id=7)

        with patch('login.permissions.authenticate_request', return_value=learner), patch.object(
            views, '_commercial_profiles_with_plan', side_effect=AssertionError('directory executed')
        ):
            response = views.commercial_users(request)

        self.assertEqual(response.status_code, 403)

    def test_directory_still_allows_staff_sessions(self):
        request = RequestFactory().get('/learner_api/commercial-users/', {'view': 'summary'})
        staff = SimpleNamespace(role='staff', subject_id=9)
        queryset = MagicMock()
        queryset.order_by.return_value = []

        with patch('login.permissions.authenticate_request', return_value=staff), patch.object(
            views, '_commercial_profiles_summary', return_value=queryset
        ):
            response = views.commercial_users(request)

        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {'count': 0, 'results': [], 'view': 'summary'})

    def test_bulk_projection_preserves_nested_values_and_saved_order(self):
        cursor = Cursor([
            [
                (7, 101, 'module-2', 201, 'week-2'),
                (7, 100, 'module-1', 200, 'week-1'),
                (8, 102, 'module-3', None, None),
            ],
            [(['component-2', 'component-1'], ['Second activity', 'First activity'], [200, 201])],
            [
                ('module', 'module-1', 'First module'),
                ('module', 'module-2', 'Second module'),
                ('module', 'module-3', 'No weeks'),
                ('week', 'week-1', 'First week'),
                ('week', 'week-2', 'Second week'),
            ],
        ])
        connection = SimpleNamespace(cursor=lambda: cursor)

        with patch.object(views, 'connections', {'enrolment': connection}):
            result = views._commercial_training_plans([7, 8])

        components = [
            {'componentId': 'component-2', 'componentTitle': 'Second activity'},
            {'componentId': 'component-1', 'componentTitle': 'First activity'},
        ]
        self.assertEqual(result, {
            7: [
                {'moduleId': 'module-2', 'moduleTitle': 'Second module', 'weeks': [
                    {'weekId': 'week-2', 'weekTitle': 'Second week', 'components': components},
                ]},
                {'moduleId': 'module-1', 'moduleTitle': 'First module', 'weeks': [
                    {'weekId': 'week-1', 'weekTitle': 'First week', 'components': components},
                ]},
            ],
            8: [{'moduleId': 'module-3', 'moduleTitle': 'No weeks', 'weeks': []}],
        })
        self.assertEqual(len(cursor.calls), 3)
        component_sql = cursor.calls[1][0]
        self.assertIn('GROUP BY component_ids', component_sql)
        self.assertNotIn(' IN (', component_sql.upper())
        self.assertIn("coalesce(component.title,'')", component_sql)
        self.assertNotIn('settings_json', component_sql)
        self.assertEqual(cursor.calls[0][1], [[7, 8]])

    def test_empty_page_never_opens_a_database_cursor(self):
        with patch.object(views, 'connections') as connections:
            self.assertEqual(views._commercial_training_plans([]), {})
        connections.assert_not_called()

    def test_explicit_bulk_plan_has_exact_legacy_row_contract(self):
        plan = [{
            'moduleId': 'module-1', 'moduleTitle': 'Module', 'weeks': [{
                'weekId': 'week-1', 'weekTitle': 'Week', 'components': [{
                    'componentId': 'component-1', 'componentTitle': 'Activity',
                }],
            }],
        }]
        profile = SimpleNamespace(
            id=7, full_name='Synthetic Learner', email='learner@example.invalid',
            phone_number='000', programme_status='Active', programme='Programme',
            cohort='Cohort', group_name='Group', programme_id='programme-1',
            cohort_id='cohort-1', group_id='group-1', training_plan=plan,
        )

        self.assertEqual(
            views._profile_commercial_row(profile, plan),
            views._profile_commercial_row(profile),
        )
