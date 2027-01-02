"""Exact RAG ownership with synthetic plans; no Django DB or network access."""
import itertools
import json
import sqlite3
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from old_otjh.service import ServiceError
from .search import ASSIGNMENT_CTES, scope_params


TABLES = {
    'modules': ('id', 'learner_id', 'curriculum_module_id', 'module_ref', 'free_course_ref'),
    'weeks': ('id', 'plan_module_id', 'curriculum_week_id', 'week_ref', 'free_week_ref'),
    'components': ('id', 'plan_week_id', 'curriculum_component_id', 'component_ref', 'free_component_ref'),
}


def fixture(canonical=False):
    return {
        'modules': [[1, 101, 'M1' if canonical else None, 'M1', None]],
        'weeks': [[1, 1, 'W1' if canonical else None, 'W1', None]],
        'components': [[1, 1, 'C1' if canonical else None, 'C1', None]],
    }


def cases():
    result = []
    for refs in itertools.product((None, '', 'canonical'), repeat=3):
        data = fixture()
        for name, ref, identity in zip(TABLES, refs, ('M1', 'W1', 'C1')):
            data[name][0][2] = identity if ref == 'canonical' else ref
        result.append((f'mixed references {refs}', data, ['C1'], 1))
    for name in TABLES:
        data = fixture()
        data[name][0][2] = 'OTHER'  # Never fall back from a populated, conflicting ID.
        result.append((f'canonical wins {name}', data, [], 0 if name != 'components' else 1))
        data = fixture()
        data[name][0][3] = None
        result.append((f'missing reference {name}', data, [], 0 if name != 'components' else 1))
        data = fixture()
        data[name][0][4] = 'native-free-course'
        result.append((f'free course {name}', data, [], 0 if name != 'components' else 1))
    data = fixture()
    data['components'].append([2, 1, 'C1', None, None])
    result.append(('canonical and legacy duplicate', data, [], 1))
    data = fixture()
    data['modules'].append([2, 101, None, 'M2', None])
    data['weeks'].append([2, 2, None, 'W2', None])
    data['components'].append([2, 2, None, 'C1', None])
    result.append(('duplicate in another module and week', data, [], 1))
    foreign = deepcopy(data)
    foreign['modules'][1][1] = 202
    result.append(('another owner does not count as a duplicate', foreign, ['C1'], 1))
    data = fixture()
    data['modules'][0][1] = 202
    result.append(('other learner owns everything', data, [], 0))
    data = fixture()
    data['weeks'].append([2, 1, 'W1', None, None])
    result.append(('duplicate week blocks week sources', data, ['C1'], 0))
    data = fixture()
    data['components'] = []
    result.append(('empty week permits no component', data, [], 1))
    return result


RESULT_SQL = ''' SELECT id AS component_id FROM owned ORDER BY id'''


class BoolAnd:
    def __init__(self):
        self.value = True

    def step(self, value):
        self.value = self.value and bool(value)

    def finalize(self):
        return self.value


class LegacyAssignmentTests(TestCase):
    def test_resolved_request_scope_avoids_rebuilding_progress_for_both_types(self):
        from ..assignment_scope import ResolvedAssignment
        for kind in ('commercial', 'apprenticeship'):
            context = {'moduleId': 'M1', '_physicalWeekId': 'W1',
                '_assignmentScope': ResolvedAssignment(101, kind, 7, 'M1', 'W1', frozenset(['C1']))}
            with self.subTest(kind=kind), patch('learner_api.canonical_learning.query',
                    return_value=[{'enrolment_id': 7, 'learner_type': kind}]), \
                    patch('learner_api.studio_scope.assigned_component_ids') as assigned:
                params = scope_params(101, 'synthetic', context, ['C1', 'FOREIGN'], True)
                self.assertEqual(params[1], ['C1'])
                self.assertEqual(params[0], 101)
                assigned.assert_not_called()

    def test_request_scope_rejects_payloads_and_cross_owner_type_or_week_reuse(self):
        from ..assignment_scope import ResolvedAssignment
        valid = ResolvedAssignment(101, 'commercial', 7, 'M1', 'W1', frozenset(['C1']))
        from dataclasses import replace
        for invalid in ({'components': ['C1']}, replace(valid, owner=202),
                replace(valid, enrolment=8), replace(valid, learner_type='apprenticeship'),
                replace(valid, module='M2'), replace(valid, week='W2')):
            with self.subTest(invalid=invalid), patch('learner_api.canonical_learning.query',
                    return_value=[{'enrolment_id': 7, 'learner_type': 'commercial'}]), \
                    patch('learner_api.studio_scope.assigned_component_ids') as assigned:
                with self.assertRaises(ServiceError):
                    scope_params(101, 'synthetic', {'moduleId':'M1','_physicalWeekId':'W1',
                        '_assignmentScope':invalid}, ['C1'], True)
                assigned.assert_not_called()

    def test_exact_owner_duplicates_canonical_precedence_and_free_course_exclusion(self):
        for label, data, expected, week_count in cases():
            with self.subTest(label=label), sqlite3.connect(':memory:') as db:
                db.create_aggregate('bool_and', 1, BoolAnd)
                sql = ASSIGNMENT_CTES
                for table, columns in TABLES.items():
                    db.execute(f'CREATE TABLE fixture_{table} ({",".join(columns)})')
                    db.executemany(f'INSERT INTO fixture_{table} VALUES ({",".join("?" for _ in columns)})', data[table])
                    sql = sql.replace(f'"Learner".learner_training_plan_{table}', f'fixture_{table}')
                # Only PostgreSQL array parameter syntax is adapted. Joins,
                # canonical precedence, grouping and duplicate counts are real SQL.
                sql = sql.replace('id=ANY(%s)', 'id IN (SELECT value FROM json_each(?))').replace('%s', '?')
                params = [101, json.dumps(['C1']), 'M1', 'W1', 'M1', 'W1']
                self.assertEqual([r[0] for r in db.execute(sql + RESULT_SQL, params)], expected)
                self.assertEqual(db.execute(sql + ' SELECT count(*) FROM owned_week', params).fetchone()[0], week_count)

    def test_both_learner_types_keep_weekly_assignment_gate_and_canonical_owner(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), \
                    patch('learner_api.canonical_learning.query', return_value=[{'enrolment_id': 7, 'learner_type': kind}]) as query, \
                    patch('learner_api.studio_scope.assigned_component_ids', return_value=['C1']) as assigned:
                params = scope_params(101, 'synthetic', {'moduleId': 'M1', '_physicalWeekId': 'W1'}, ['C1', 'FOREIGN'], True)
                self.assertEqual(params, [101, ['C1'], 'M1', 'W1', 'M1', 'W1', 'synthetic', 'M1', 'W1', ['C1'], True, ['C1']])
                assigned.assert_called_once_with(kind, 7, 'M1', 'W1')
                self.assertEqual(query.call_args.args[1], [101])

    def test_missing_or_ambiguous_owner_fails_closed(self):
        for profiles in ([], [{'enrolment_id': 7}] * 2):
            with patch('learner_api.canonical_learning.query', return_value=profiles), \
                    patch('learner_api.studio_scope.assigned_component_ids') as assigned:
                with self.assertRaises(ServiceError):
                    scope_params(101, 'synthetic', {'moduleId': 'M1'}, ['C1'], True)
                assigned.assert_not_called()

    def test_revoked_week_does_not_fall_back_to_saved_refs(self):
        with patch('learner_api.canonical_learning.query', return_value=[{'enrolment_id': 7, 'learner_type': 'commercial'}]), \
                patch('learner_api.studio_scope.assigned_component_ids', side_effect=ServiceError('Week not found.', 'not_found', 404)):
            with self.assertRaises(ServiceError):
                scope_params(101, 'synthetic', {'moduleId': 'M1', '_physicalWeekId': 'W1'}, ['C1'], True)
