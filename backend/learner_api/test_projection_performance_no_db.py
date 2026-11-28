from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .projection_performance import ProjectionPerformance


class ProjectionPerformanceTests(SimpleTestCase):
    def test_records_query_and_stage_without_sql_or_personal_data(self):
        measurement = ProjectionPerformance(
            'overview-week', kind='apprenticeship', learner_id=265, section='overview',
        )
        with measurement.stage('activities'):
            self.assertEqual(measurement.execute(lambda *_: 'ok', 'SELECT secret', [], False, {}), 'ok')

        fields = measurement.fields()
        self.assertEqual(fields['query_count'], 1)
        self.assertEqual(fields['query_count_by_alias'], {'unknown': 1})
        self.assertEqual(fields['learner_id'], 265)
        self.assertIn('activities', fields['stage_durations_ms'])
        self.assertNotIn('sql', fields)

    def test_error_log_contains_only_structured_projection_fields(self):
        measurement = ProjectionPerformance('metrics', kind='commercial', learner_id=12)
        with patch('learner_api.projection_performance.log.info') as info:
            measurement.emit(status='error')
        payload = info.call_args.args[1]
        self.assertEqual(payload['status'], 'error')
        self.assertEqual(payload['projection'], 'metrics')
        self.assertNotIn('email', payload)

    def test_failed_stage_is_retained_for_database_error_diagnostics(self):
        measurement = ProjectionPerformance('training-plan-dashboard', kind='commercial', learner_id=12)
        with self.assertRaisesMessage(RuntimeError, 'failed'):
            with measurement.stage('overview'):
                raise RuntimeError('failed')
        self.assertEqual(measurement.failed_stage, 'overview')

    def test_records_each_database_alias_without_storing_sql(self):
        measurement = ProjectionPerformance('overview-week', kind='commercial', learner_id=12)
        measurement.execute_for('default', lambda *_: None, 'SELECT private', [], False, {})
        measurement.execute_for('enrolment', lambda *_: None, 'SELECT private', [], False, {})

        fields = measurement.fields()
        self.assertEqual(fields['query_count'], 2)
        self.assertEqual(fields['query_count_by_alias'], {'default': 1, 'enrolment': 1})
        self.assertEqual(set(fields['db_duration_ms_by_alias']), {'default', 'enrolment'})
        self.assertNotIn('sql', fields)

    def test_failed_statement_and_sqlstate_are_diagnostic_only(self):
        class DriverError(RuntimeError):
            sqlstate = '57014'

        measurement = ProjectionPerformance('monthly', kind='commercial', learner_id=12)
        with self.assertRaises(DriverError):
            measurement.execute_for(
                'enrolment',
                lambda *_: (_ for _ in ()).throw(DriverError('cancelled')),
                'SELECT  *\nFROM curriculum.modules WHERE id=%s',
                ['private-value'], False, {},
            )

        self.assertEqual(measurement.failed_query_alias, 'enrolment')
        self.assertEqual(measurement.failed_sqlstate, '57014')
        self.assertEqual(
            measurement.failed_statement,
            'SELECT * FROM curriculum.modules WHERE id=%s',
        )
        self.assertNotIn('failed_statement', measurement.fields())
        self.assertNotIn('private-value', measurement.failed_statement)

    def test_opt_in_inventory_groups_statement_without_parameters(self):
        cursor = SimpleNamespace(rowcount=3)
        with patch.dict('os.environ', {'LMS_DASHBOARD_QUERY_INVENTORY': '1'}):
            measurement = ProjectionPerformance('overview', kind='commercial', learner_id=12)
        for value in ('private-value', 'another-private-value'):
            measurement.execute_for('enrolment', lambda *_: None,
                'SELECT id FROM curriculum.modules WHERE learner_id=%s',
                [value], False, {'cursor': cursor})

        inventory = measurement.fields()['query_inventory']
        self.assertEqual(len(inventory), 1)
        self.assertEqual(inventory[0]['count'], 2)
        self.assertEqual(inventory[0]['returned_rows'], 6)
        self.assertEqual(inventory[0]['alias'], 'enrolment')
        self.assertIn('test_projection_performance_no_db.py', inventory[0]['caller'])
        self.assertNotIn('private-value', inventory[0]['statement'])
