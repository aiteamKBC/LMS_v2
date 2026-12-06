"""Canonical stored hierarchy and non-destructive create outcomes, without a DB."""
import inspect
import json
from unittest.mock import Mock

from django.http import JsonResponse
from django.test import SimpleTestCase

from curriculum_api.catalogue.api import cohort_commands, group_commands
from curriculum_api.catalogue.api.responses import json_error
from curriculum_api.catalogue.application.delivery_reads import build_cohorts_and_groups
from curriculum_api.catalogue.domain.archive_policy import programme_deleted_row
from curriculum_api.catalogue.domain.values import clean_str, normalise


class StoredDeliveryRecordsTests(SimpleTestCase):
    def read(self, include_archived):
        return build_cohorts_and_groups(
            include_archived=include_archived, include_learner_counts=False,
            source={
                'cohorts': [{'cohortId': 'C', 'status': 'active', 'groupIds': ['STALE']},
                            {'cohortId': 'C-OLD', 'status': 'inactive'}],
                'groups': [{'id': 'G', 'cohortId': 'C', 'moduleIds': ['STALE'], 'modules': ['Old name']},
                           {'id': 'G-OLD', 'cohortId': 'C-OLD', 'status': 'inactive'}],
                'modules': [{'module_catalogue_id': 'M', 'cohort_id': 'C', 'group_id': 'MISSING', 'title': 'Module'}],
            },
            active_learner_delivery_counts=Mock(side_effect=AssertionError('Unexpected count read')),
            cohort_authoring_detail_rows=Mock(), group_authoring_detail_rows=Mock(),
            programme_deleted_row=programme_deleted_row, safe_module_index_rows=Mock(),
        )

    def test_orphan_module_does_not_invent_group_or_resurrect_stale_arrays(self):
        cohorts, groups = self.read(False)
        self.assertEqual([group['id'] for group in groups], ['G'])
        self.assertEqual(cohorts[0]['groups'], ['G'])
        self.assertEqual(groups[0]['moduleIds'], [])
        self.assertEqual(groups[0]['modules'], [])
        self.assertEqual(cohorts[0]['moduleIds'], ['M'])

    def test_include_archived_exposes_actual_inactive_records(self):
        cohorts, groups = self.read(True)
        self.assertEqual([cohort['id'] for cohort in cohorts], ['C', 'C-OLD'])
        self.assertEqual([group['id'] for group in groups], ['G', 'G-OLD'])
        self.assertEqual(cohorts[1]['status'], 'inactive')
        self.assertTrue(groups[1]['isProgrammeDeleted'])


class CreateIdentityTests(SimpleTestCase):
    def invoke(self, kind, *, same_id=False, archived=False):
        function = inspect.unwrap(getattr(cohort_commands if kind == 'cohort' else group_commands,
                                          'create_curriculum_' + kind))
        capabilities = {name: Mock() for name, parameter in inspect.signature(function).parameters.items()
                        if name != 'payload' and parameter.default is inspect.Parameter.empty}
        capabilities.update(JsonResponse=JsonResponse, json_error=json_error, clean_str=clean_str,
                            normalise=normalise, require_fields=lambda *_: [],
                            archived_authoring_ids=lambda *_: {'OLD'} if archived else set())
        generated_id = 'OLD' if same_id or archived else 'NEW'
        if kind == 'cohort':
            detail = {'cohortId': 'OLD', 'cohortName': 'Same name', 'programmeId': 'P', 'startDate': '2020-01-01'}
            capabilities.update(unique_cohort_id=lambda *_: generated_id,
                                canonical_programme_id=lambda *_: 'P',
                                cohort_authoring_detail_rows=lambda: [detail],
                                curriculum_cohort_from_authoring_detail=lambda value: value)
            payload = {'name': 'Same name', 'programme': 'Programme', 'startDate': '2030-01-01'}
        else:
            detail = {'id': 'OLD', 'name': 'Same name', 'cohortId': 'C', 'programmeId': 'P', 'coach': 'Existing coach'}
            capabilities.update(unique_group_id=lambda *_: generated_id,
                                resolve_cohort_row=lambda *_: {'cohort_id': 'C', 'programme_id': 'P'},
                                group_authoring_detail_rows=lambda: [detail],
                                curriculum_group_from_authoring_detail=lambda value: value)
            payload = {'name': 'Same name', 'cohortId': 'C', 'coach': 'Replacement coach'}
        response = function(payload, **capabilities)
        for name in ('update_authoring_rows', 'update_cohort_fields', 'update_group_fields',
                     'persist_cohort_authoring_detail', 'persist_group_authoring_detail'):
            if name in capabilities:
                capabilities[name].assert_not_called()
        return response, detail

    def test_namesake_create_returns_conflict_without_overwriting(self):
        for kind in ('cohort', 'group'):
            with self.subTest(kind=kind):
                response, _ = self.invoke(kind)
                self.assertEqual(response.status_code, 409)
                self.assertEqual(json.loads(response.content)['existingId'], 'OLD')

    def test_same_id_retry_returns_existing_record_unchanged(self):
        for kind in ('cohort', 'group'):
            with self.subTest(kind=kind):
                response, detail = self.invoke(kind, same_id=True)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(json.loads(response.content), {'created': False, kind: detail})

    def test_explicit_archived_id_requires_restore_action(self):
        for kind in ('cohort', 'group'):
            with self.subTest(kind=kind):
                response, _ = self.invoke(kind, archived=True)
                self.assertEqual(response.status_code, 409)
