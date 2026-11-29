"""Independent calendar inputs batch; scoped reads never broaden their scope."""
from unittest import TestCase
from unittest.mock import Mock
from curriculum_api.catalogue.infrastructure.calendar_rows import read_inputs


class CalendarInputBatchTests(TestCase):
    def read(self, **options):
        modules = [{'module_catalogue_id': 'M1', 'group_id': 'G1', 'cohort_id': 'C1'}]
        fetch = Mock(side_effect=lambda table, *args, **kwargs: modules if table == 'modules' else [])
        batch = Mock()
        result = read_inputs(authoring_fetch_all=fetch, prefetch_authoring_reads=batch,
            modules_table='modules', groups_table='groups', cohorts_table='cohorts',
            group_order='group_name', cohort_order='cohort_name', module_fields=('id',),
            excluded_module_columns=('content',), **options)
        return result, fetch, batch

    def test_batch_and_followup_reads_use_identical_projections(self):
        for schedule in (False, True):
            with self.subTest(schedule=schedule):
                result, fetch, batch = self.read(schedule=schedule)
                batch.assert_called_once()
                self.assertEqual(len(batch.call_args.args[0]), 3)
                for (args, kwargs), call in zip(batch.call_args.args[0], fetch.call_args_list):
                    self.assertEqual((args, kwargs), (call.args, call.kwargs))
                self.assertEqual(result[0][0]['module_catalogue_id'], 'M1')

    def test_scoped_parents_remain_targeted(self):
        for scope in ({'module_ids': ['M1']}, {'programme_id': 'P1'}):
            with self.subTest(scope=scope):
                _, fetch, batch = self.read(**scope)
                batch.assert_not_called()
                self.assertEqual(fetch.call_args_list[1].args, ('groups', 'group_id in (%s)', ['G1']))
                self.assertEqual(fetch.call_args_list[2].args, ('cohorts', 'cohort_id in (%s)', ['C1']))

    def test_empty_scope_performs_no_reads(self):
        result, fetch, batch = self.read(module_ids=[])
        self.assertEqual(result, ([], [], []))
        fetch.assert_not_called()
        batch.assert_not_called()
