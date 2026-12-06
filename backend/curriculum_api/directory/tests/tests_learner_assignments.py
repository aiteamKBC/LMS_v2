from curriculum_api.catalogue.tests.parity.composition_test_support import composition_patch
from curriculum_api.catalogue.tests.parity.composition_test_support import composition_fixture
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.db import DatabaseError, connections
from django.test import RequestFactory, SimpleTestCase, TransactionTestCase

from curriculum_api import learner_assignments as assignments
from learner_api import free_course_catalogue
from learner_api.learning_plan import _serialize


def learner(plan=None, **overrides):
    return SimpleNamespace(**{
        'id': 1, 'pk': 1, 'username': 'Ahmed', 'email': 'ahmed@example.com',
        'programme': 'Original programme', 'cohort': 'Original cohort', 'group': 'Original group',
        'employer': 'Al Fanar', 'organization': '', 'programme_status': 'Active',
        'learner_type': 'commercial', 'learning_plan': plan, 'training_plan': None,
        'save': Mock(), 'free_courses': [], **overrides,
    })


MODULE = {'id': 'MOD-1', 'name': 'Leadership', 'scope': 'module', 'programmeName': 'Business', 'programmeId': 'PROG-1', 'moduleIds': ['MOD-1']}
COHORT = {**MODULE, 'id': 'COHORT-1', 'name': 'September', 'scope': 'cohort',
          'moduleIds': ['MOD-1', 'MOD-2'], 'groupIds': {'G1'}}
CATALOGUE = {key: {'moduleId': key, 'moduleTitle': key, 'hours': 1, 'programmeId': 'PROG-1', 'programmeName': 'Business'} for key in ('MOD-1', 'MOD-2', 'OLD')}


class AssignmentTests(SimpleTestCase):
    def setUp(self):
        self.profiles = self.enterContext(patch.object(assignments, 'LearnerProfile'))
        # The canonical profile, snapshot and reconciliation ports are the only
        # plan storage used by the normalized assignment service.
        self.canonical = {}

        def initial_ids(row):
            source = row.training_plan if row.training_plan is not None else row.learning_plan
            return [entry['moduleId'] for entry in source or []]

        def profile_for(row):
            self.canonical.setdefault(row.pk, initial_ids(row))
            return SimpleNamespace(id=row.pk)

        def snapshot(profile_id, **_kwargs):
            return SimpleNamespace(plan=[{'moduleId': value} for value in self.canonical[profile_id]])

        def reconcile(row, module_ids, **_kwargs):
            profile_for(row)
            changed = list(module_ids) != self.canonical[row.pk]
            self.canonical[row.pk] = list(module_ids)
            return SimpleNamespace(id=row.pk), SimpleNamespace(changed=changed), None

        self.enterContext(patch.object(assignments.plans, '_canonical_profile_for', side_effect=profile_for))
        self.enterContext(patch.object(assignments, 'training_plan_snapshot', side_effect=snapshot))
        self.reconcile = self.enterContext(patch.object(
            assignments.plans, 'reconcile_canonical_module_selection', side_effect=reconcile,
        ))
        # Membership comes from normalized records; no database here.
        self.members = set()
        self.cohort_members = {}
        self.enterContext(patch.object(assignments, '_module_members', side_effect=lambda target, cache: self.members))
        self.enterContext(patch.object(assignments, '_cohort_members', side_effect=lambda target, cache: self.cohort_members))
        self.enterContext(patch.object(assignments, '_plan_row_counts', return_value={}))
        self.placement = {'programme_id': 'PROG-1', 'cohort_id': 'OTHER', 'group_id': None}
        self.enterContext(patch.object(assignments, 'placement_ids', side_effect=lambda row: self.placement))

    def test_module_assignment_preserves_placement_and_detailed_existing_plan(self):
        old = {'moduleId': 'OLD', 'weeks': [{'weekId': 'W1', 'components': [{'componentId': 'C1'}]}]}
        row = learner([old])
        self.assertTrue(assignments._assign(row, MODULE, CATALOGUE, {}))
        self.assertEqual(self.canonical[row.pk], ['OLD', 'MOD-1'])
        self.assertEqual(row.learning_plan[0]['weeks'], old['weeks'])
        self.assertEqual((row.programme, row.cohort, row.group, row.employer), ('Original programme', 'Original cohort', 'Original group', 'Al Fanar'))
        row.save.assert_not_called()
        self.profiles.objects.filter.assert_not_called()
        self.assertEqual(self.reconcile.call_args.args[1], ['OLD', 'MOD-1'])

    def test_single_module_after_empty_plan_never_inherits_group_siblings(self):
        row = learner([])
        assignments._assign(row, MODULE, CATALOGUE, {})
        self.assertEqual(self.canonical[row.pk], ['MOD-1'])
        with patch.object(assignments.plans, 'placement_ids',
                          return_value={**self.placement, 'group_id': 'GROUP-1'}), \
                patch.object(assignments.plans, '_group_module_ids', return_value=['MOD-2']), \
                patch.object(assignments.plans, '_programme_modules', return_value=list(CATALOGUE.values())), \
                patch.object(assignments.plans, '_all_modules', return_value=list(CATALOGUE.values())), \
                patch.object(assignments.plans, '_modules_by_id',
                             return_value={'MOD-1': CATALOGUE['MOD-1']}), \
                patch.object(assignments.plans, '_meetings', return_value=([], '')), \
                patch.object(assignments.plans, '_canonical_free_course_assignment_ids', return_value=[]), \
                patch.object(assignments.plans, '_canonical_free_course_assignment_version', return_value='synthetic-free-v1'), \
                patch.object(free_course_catalogue, 'builder_free_courses', return_value=[]):
            # The serializer receives normalized assignments explicitly; it
            # must not merge the independently available group preset.
            data = _serialize(row, canonical_plan=[{'moduleId': 'MOD-1'}], plan_version='synthetic-plan-v1')
            self.assertEqual([entry['moduleId'] for entry in data['plan']], ['MOD-1'])
            self.assertEqual([entry['moduleId'] for entry in data['preset']], ['MOD-2'])
            self.assertEqual(data['planVersion'], 'synthetic-plan-v1')
            self.assertEqual(data['inheritedCount'], 0)

    def test_unpersisted_json_does_not_invent_inherited_modules(self):
        row = learner()
        assignments._assign(row, MODULE, CATALOGUE, {})
        self.assertEqual(self.canonical[row.pk], ['MOD-1'])

    def test_commercial_plan_column_is_used_even_when_explicitly_empty(self):
        row = learner([{'moduleId': 'OLD'}], training_plan=[])
        assignments._assign(row, MODULE, CATALOGUE, {})
        self.assertEqual(self.canonical[row.pk], ['MOD-1'])
        self.assertEqual(row.training_plan, [])
        self.assertEqual(row.learning_plan, [{'moduleId': 'OLD'}])
        row.save.assert_not_called()

    def test_cohort_includes_every_target_module_and_preserves_other_modules(self):
        row = learner([{'moduleId': 'OLD'}], _state=SimpleNamespace(db='enrolment'))
        profile_query = self.profiles.objects.using.return_value.filter.return_value
        profile_query.update.return_value = 1
        assignments._assign(row, COHORT, CATALOGUE, {})
        self.assertEqual(self.canonical[row.pk], ['OLD', 'MOD-1', 'MOD-2'])
        # Placement belongs to the linked profile; registration display fields
        # are no longer a second writable placement source.
        self.assertEqual((row.programme, row.cohort, row.group), ('Original programme', 'Original cohort', 'Original group'))
        self.profiles.objects.using.assert_called_once_with('enrolment')
        self.profiles.objects.using.return_value.filter.assert_called_once_with(enrolment_id=row.pk)
        profile_query.update.assert_called_once_with(
            programme_id='PROG-1', cohort_id='COHORT-1', group_id=None)
        row.save.assert_not_called()

    def test_repeat_assignment_does_not_write_or_duplicate_modules(self):
        row = learner([{'moduleId': 'MOD-1', 'assignmentMode': 'explicit'}])
        self.members = {'1'}
        self.assertFalse(assignments._assign(row, MODULE, CATALOGUE, {}))
        row.save.assert_not_called()

    def test_existing_cohort_member_missing_modules_can_be_assigned(self):
        row = learner([{'moduleId': 'MOD-1'}])
        self.placement = {'programme_id': 'PROG-1', 'cohort_id': 'COHORT-1', 'group_id': 'G1'}
        self.cohort_members = {'MOD-1': {'1'}, 'MOD-2': set()}
        self.assertFalse(assignments._payload(COHORT, [row])['learners'][0]['assigned'])
        self.cohort_members = {'MOD-1': {'1'}, 'MOD-2': {'1'}}
        self.assertTrue(assignments._payload(COHORT, [row])['learners'][0]['assigned'])

    def test_cohort_directory_reads_the_normalized_records_not_the_json_plan(self):
        self.placement = {'programme_id': 'PROG-1', 'cohort_id': 'COHORT-1', 'group_id': None}
        # 1: JSON plan lists both modules, the normalized records do not -> not assigned.
        # 2: empty JSON plan, Module Builder rows for both -> assigned.
        self.cohort_members = {'MOD-1': {'2'}, 'MOD-2': {'2'}}
        with patch.object(assignments, '_plan_row_counts', return_value={'2': 5}):
            data = assignments._payload(COHORT, [
                learner([{'moduleId': 'MOD-1'}, {'moduleId': 'MOD-2'}]), learner([], id=2, pk=2)])
        self.assertEqual([(row['assigned'], row['moduleCount']) for row in data['learners']], [(False, 0), (True, 5)])
        self.assertEqual(data['totals'], {'learnerCount': 2, 'assignedCount': 1})

    def test_cohort_assignment_reconciles_only_the_canonical_selection(self):
        row = learner([{'moduleId': 'OLD'}], _state=SimpleNamespace(db='default'))
        self.profiles.objects.using.return_value.filter.return_value.update.return_value = 1
        self.assertTrue(assignments._assign(row, COHORT, CATALOGUE, {}))
        self.assertEqual(self.canonical[row.pk], ['OLD', 'MOD-1', 'MOD-2'])
        self.reconcile.assert_called_once()

    def test_cohort_removal_reconciles_only_its_canonical_modules(self):
        row = learner([{'moduleId': 'OLD'}, {'moduleId': 'MOD-1'}, {'moduleId': 'MOD-2'}])
        self.placement = {'programme_id': 'PROG-1', 'cohort_id': 'COHORT-1', 'group_id': None}
        self.cohort_members = {'MOD-1': {'1'}, 'MOD-2': {'1'}}
        self.assertTrue(assignments._unassign(row, COHORT, CATALOGUE, {}))
        self.assertEqual(self.canonical[row.pk], ['OLD'])
        self.assertEqual(row.learning_plan, [
            {'moduleId': 'OLD'}, {'moduleId': 'MOD-1'}, {'moduleId': 'MOD-2'},
        ])

    def test_directory_includes_company_and_accurate_assignment_state(self):
        with composition_patch('curriculum_api.learner_status_counts.module_member_enrolment_ids', return_value={'2'}):
            data = assignments._payload(MODULE, [learner([]), learner([{'moduleId': 'MOD-1'}], pk=2)])
        self.assertEqual(data['totals'], {'learnerCount': 2, 'assignedCount': 1})
        self.assertEqual(data['learners'][0]['company'], 'Al Fanar')

    def test_directory_exposes_profile_lifecycle_status_separately_from_programme_status(self):
        row = learner([], programme_status='Onboarding')
        profile = SimpleNamespace(lifecycle_status='active')
        with composition_patch('curriculum_api.learner_status_counts.module_member_enrolment_ids', return_value=set()), \
                patch.object(assignments, 'placement_profile', return_value=profile):
            data = assignments._payload(MODULE, [row])
        self.assertEqual(data['learners'][0]['programmeStatus'], 'Onboarding')
        self.assertEqual(data['learners'][0]['lifecycleStatus'], 'active')

    def test_target_collects_modules_in_all_cohort_groups(self):
        from curriculum_api import views
        cohort = {'cohort_id': 'COHORT-1', 'cohort_name': 'September', 'programme_name': 'Business'}
        def rows(table, *args):
            if table == views.GROUPS_TABLE:
                return [{'group_id': 'G1'}, {'group_id': 'G2'}]
            return [
                {'module_catalogue_id': 'MOD-1', 'cohort_id': 'COHORT-1'},
                {'module_catalogue_id': 'MOD-2', 'group_id': 'G2'},
                {'module_catalogue_id': 'OUTSIDE', 'cohort_id': 'COHORT-2'},
                {'module_catalogue_id': 'ARCHIVED', 'cohort_id': 'COHORT-1', 'deleted_at': '2026-01-01'},
            ]
        with composition_fixture(views, 'resolve_cohort_row', return_value=cohort), \
                composition_fixture(views, 'authoring_fetch_all', side_effect=rows), \
                composition_fixture(views, 'curriculum_row_effectively_deleted', side_effect=lambda row: bool(row.get('deleted_at'))):
            self.assertEqual(assignments._target('cohort', 'COHORT-1')['moduleIds'], ['MOD-1', 'MOD-2'])

    def test_module_target_prefers_stored_catalogue_identifier(self):
        from curriculum_api import views
        row = {'module_catalogue_id': 'MOD-1', 'title': 'Leadership'}
        with composition_fixture(views, 'resolve_stored_module_catalogue_id', return_value='MOD-1') as resolve, \
                composition_fixture(views, 'authoring_fetch_all', return_value=[row]), \
                composition_fixture(views, 'curriculum_row_effectively_deleted', return_value=False):
            target = assignments._target('module', 'MOD-1')
        resolve.assert_called_once_with('MOD-1')
        self.assertEqual(target['moduleIds'], ['MOD-1'])


class AssignmentEndpointTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.enterContext(patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin')))
        self.enterContext(patch.object(assignments, '_target', return_value=MODULE))
        self.enterContext(patch.object(assignments.plans, '_all_modules', return_value=list(CATALOGUE.values())))
        self.atomic = self.enterContext(patch.object(assignments.transaction, 'atomic', side_effect=lambda **kw: nullcontext()))
        self.model = self.enterContext(patch.object(assignments, 'EnrolmentUser'))
        self.model.all_learners.db = 'enrolment'
        self.sources = self.model.all_learners.using.return_value
        self.sources.filter.return_value.count.return_value = 1
        self.sources.select_for_update.return_value.filter.return_value.first.return_value = learner([])
        self.invalidate = self.enterContext(patch('curriculum_api.views.invalidate_curriculum_cache'))

    def post(self, data):
        return assignments.module_learner_assignments(self.factory.post('/', json.dumps(data), content_type='application/json'), 'MOD-1')

    def delete(self, data):
        request = self.factory.delete('/', json.dumps(data), content_type='application/json')
        return assignments.module_learner_assignments(request, 'MOD-1')

    def test_post_adds_only_selected_learners_with_row_locks(self):
        with patch.object(assignments, '_assign', return_value=True) as assign:
            response = self.post({'learnerIds': ['1', '1']})
        self.assertEqual(response.status_code, 200)
        assign.assert_called_once()
        self.atomic.assert_called_once_with(using='enrolment')
        self.sources.select_for_update.return_value.filter.assert_called_once_with(pk=1)
        self.invalidate.assert_called_once()

    def test_delete_removes_only_selected_learners(self):
        with patch.object(assignments, '_unassign', return_value=True) as unassign:
            response = self.delete({'learnerIds': ['1']})
        self.assertEqual(response.status_code, 200)
        # Four, like _assign: three left `cache` unbound and raised TypeError.
        self.assertEqual(len(unassign.call_args.args), 4)
        self.assertEqual(unassign.call_args.args[1], MODULE)
        self.atomic.assert_called_once_with(using='enrolment')
        self.invalidate.assert_called_once()

    def test_malformed_or_empty_ids_do_not_write(self):
        with patch.object(assignments, '_assign') as assign:
            for ids in ([], [True], ['abc'], [0], [{}], ['²'], ['99999999999999999999'], '1'):
                with self.subTest(ids=ids):
                    self.assertEqual(self.post({'learnerIds': ids}).status_code, 400)
        assign.assert_not_called()

    def test_unknown_id_aborts_whole_selection_before_writing(self):
        self.sources.filter.return_value.count.return_value = 1
        with patch.object(assignments, '_assign') as assign:
            self.assertEqual(self.post({'learnerIds': ['1', '2']}).status_code, 400)
        assign.assert_not_called()

    def test_database_error_does_not_report_success(self):
        with patch.object(assignments, '_assign', side_effect=DatabaseError('failed')):
            self.assertEqual(self.post({'learnerIds': ['1']}).status_code, 503)
        self.invalidate.assert_not_called()

    def test_delete_removes_only_selected_learner(self):
        request = self.factory.delete('/', json.dumps({'learnerIds': ['1']}), content_type='application/json')
        # autospec: a bare Mock accepts any arity, which is how _unassign
        # shipped taking one fewer argument than _handle passes it.
        with patch.object(assignments, '_unassign', return_value=True, autospec=True) as unassign:
            response = assignments.module_learner_assignments(request, 'MOD-1')
        self.assertEqual(response.status_code, 200)
        unassign.assert_called_once()
        self.invalidate.assert_called_once()

    def test_learners_cannot_read_or_write_directory(self):
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='learner')):
            self.assertEqual(self.post({'learnerIds': ['1']}).status_code, 403)
            response = assignments.module_learner_assignments(self.factory.get('/'), 'MOD-1')
            self.assertEqual(response.status_code, 403)

    def test_retired_target_is_rejected(self):
        with patch.object(assignments, '_target', return_value=None):
            self.assertEqual(self.post({'learnerIds': ['1']}).status_code, 404)


class ModuleRosterTests(SimpleTestCase):
    @staticmethod
    def roster(model, profiles):
        query = model.objects.select_related.return_value.filter.return_value
        query.prefetch_related.return_value.distinct.return_value = profiles

    def test_direct_assignment_is_visible_without_changing_other_scope_membership(self):
        modules = SimpleNamespace(all=lambda: [SimpleNamespace(module_ref='MOD-1')])
        profile = SimpleNamespace(
            pk=2, enrolment_id=91, full_name='Direct learner', email='direct@example.com',
            programme='Other programme', programme_status='Active', cohort='Other cohort',
            cohort_id='COHORT-OTHER', group_name='Other group', group_id='GROUP-OTHER',
            lifecycle_status='active', coach_name='', coach_email='', progress_variance=None, otjh_status='',
            plan_modules=modules,
        )
        with patch.object(assignments, 'LearnerProfile') as model:
            self.roster(model, [profile])
            roster = assignments.module_assignment_roster('MOD-1', [])
        self.assertEqual([row['id'] for row in roster], [2])
        self.assertEqual(roster[0]['enrolmentId'], 91)
        self.assertEqual(roster[0]['programme'], 'Other programme')
        self.assertEqual(roster[0]['cohortId'], 'COHORT-OTHER')
        from curriculum_api.views import learner_authored_plan
        assigned_plan = learner_authored_plan(
            {
                'moduleIds': {'MOD-1'},
                'moduleRows': [{'module_catalogue_id': 'MOD-1'}],
                'otjhByModule': {'MOD-1': 12},
                'ksbByModule': {'MOD-1': {'K1': 2}},
                'unknownHoursModuleIds': set(),
            },
            {**roster[0], 'assignedModuleIds': ['MOD-1']},
            unmatched='none',
        )
        self.assertEqual(assigned_plan, {
            'otjh': 12, 'ksbWeights': {'K1': 2}, 'basis': 'assigned_modules',
            'state': 'ready', 'hoursAvailable': True, 'moduleIds': ['MOD-1'],
        })

    def test_explicit_module_only_plan_is_excluded_from_sibling_roster(self):
        profile = SimpleNamespace(
            pk=1,
            plan_modules=SimpleNamespace(all=lambda: [SimpleNamespace(module_ref='MOD-1')]),
        )
        with patch.object(assignments, 'LearnerProfile') as model:
            self.roster(model, [profile])
            self.assertEqual(assignments.module_assignment_roster('MOD-2', [{'id': 1, 'name': 'Same group'}]), [])


class AssignmentTransactionTests(TransactionTestCase):
    """Exercise a real transaction on isolated SQLite, never the configured server."""
    databases = {'default', 'enrolment'}

    def setUp(self):
        self.assertEqual(connections['default'].vendor, 'sqlite')
        with connections['default'].cursor() as cursor:
            cursor.execute('CREATE TABLE assignment_atomic_probe (learner_id integer)')
        self.enterContext(patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin')))
        self.enterContext(patch.object(assignments, '_target', return_value=MODULE))
        self.enterContext(patch.object(assignments.plans, '_all_modules', return_value=list(CATALOGUE.values())))
        self.enterContext(patch('curriculum_api.views.invalidate_curriculum_cache'))
        self.model = self.enterContext(patch.object(assignments, 'EnrolmentUser'))
        self.model.all_learners.db = 'default'
        self.sources = self.model.all_learners.using.return_value
        self.sources.filter.return_value.count.return_value = 2
        rows = {1: learner([]), 2: learner([], pk=2)}
        self.sources.select_for_update.return_value.filter.side_effect = (
            lambda pk: SimpleNamespace(first=lambda: rows.get(pk)))

    def tearDown(self):
        with connections['default'].cursor() as cursor:
            cursor.execute('DROP TABLE assignment_atomic_probe')
        super().tearDown()

    def test_failure_on_one_learner_keeps_the_others_saved_and_names_it(self):
        # This used to assert the opposite -- one failure rolled the whole
        # selection back. Holding every learner's plan write open in a single
        # transaction is what ran a fifteen-learner save past the gateway
        # timeout, so each learner now commits alone and the response names the
        # ones to retry. Changed deliberately with the module builder redesign.
        def save(row, *_):
            if row.pk == 2:
                raise DatabaseError('Second learner failed')
            with connections['default'].cursor() as cursor:
                cursor.execute('INSERT INTO assignment_atomic_probe (learner_id) VALUES (%s)', [row.pk])
            return True
        request = RequestFactory().post('/', json.dumps({'learnerIds': ['1', '2']}), content_type='application/json')
        with patch.object(assignments, '_assign', side_effect=save):
            response = assignments.module_learner_assignments(request, 'MOD-1')
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body['failedIds'], ['2'])
        self.assertEqual(body['changedCount'], 1)
        with connections['default'].cursor() as cursor:
            cursor.execute('SELECT learner_id FROM assignment_atomic_probe')
            self.assertEqual([row[0] for row in cursor.fetchall()], [1])

    def test_a_failing_learner_leaves_no_half_written_row_of_its_own(self):
        self.sources.filter.return_value.count.return_value = 1
        def save(row, *_):
            with connections['default'].cursor() as cursor:
                cursor.execute('INSERT INTO assignment_atomic_probe (learner_id) VALUES (%s)', [row.pk])
            raise DatabaseError('Failed after writing')
        request = RequestFactory().post('/', json.dumps({'learnerIds': ['1']}), content_type='application/json')
        with patch.object(assignments, '_assign', side_effect=save):
            response = assignments.module_learner_assignments(request, 'MOD-1')
        self.assertEqual(response.status_code, 503)
        with connections['default'].cursor() as cursor:
            cursor.execute('SELECT COUNT(*) FROM assignment_atomic_probe')
            self.assertEqual(cursor.fetchone()[0], 0)
