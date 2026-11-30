"""Current-schema regressions for the SM-03 through SM-14 closure batch."""

import inspect
import json
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from curriculum_api.week_visibility import visible_child_sql

from . import (
    canonical_learning,
    curriculum,
    employer_portal,
    evidence,
    historical_evidence,
    linked_recordings,
    lms_alias_reconciliation,
    module_shift,
    monthly_log_sources,
    personal_learning_review,
    student_activity_data,
)


class SchemaCompatibilityClosureTests(SimpleTestCase):
    def test_sm03_evidence_files_is_the_only_metadata_lifecycle(self):
        source = inspect.getsource(evidence)
        self.assertIn('"Learner"."evidence_files"', source)
        self.assertNotIn('"Learner"."Evidence"', source)
        self.assertIn('returning " + EVIDENCE_AUDIT_SQL', source)
        self.assertIn('learner_profile_id = %s', source)

    def test_sm04_programme_catalogue_uses_status_visibility(self):
        request = RequestFactory().get('/learner_api/curriculum/programmes/')
        with patch.object(curriculum, '_rows', return_value=[{'name': 'Programme A'}]) as read:
            response = curriculum.programmes(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'results': ['Programme A']})
        sql = read.call_args.args[0]
        self.assertIn('programmes."status" not in', sql)
        self.assertNotIn('is_archived', sql)

    def test_sm05_manual_documents_keep_canonical_learner_ownership(self):
        source = inspect.getsource(historical_evidence.manual_documents)
        self.assertIn('d.learner_id=%s', source)
        self.assertIn('r.learner_id=d.learner_id', source)
        self.assertNotIn('d.aptem_id', source)

    def test_sm06_monthly_learner_programme_comes_from_normalized_id(self):
        with patch.object(monthly_log_sources, 'query', return_value=[]) as query, \
             patch.object(monthly_log_sources, 'learner_coach_sql', return_value='p.coach_email'):
            self.assertEqual(monthly_log_sources.learners('coach@example.test', 'Learner'), [])
        sql = query.call_args.args[0]
        self.assertIn('programme.programme_id=u.programme_id', sql)
        self.assertIn('programme.name AS programme', sql)
        self.assertNotIn('u."Programme"', sql)

    def test_sm07_employer_only_loads_concrete_source_fields(self):
        source = inspect.getsource(employer_portal.employer_dashboard_metrics)
        only_fields = source.split('fields = ', 1)[1].split('learners = ', 1)[0]
        for retired_property in ("'programme'", "'cohort'", "'group'", "'group_name'"):
            self.assertNotIn(retired_property, only_fields)
        for canonical_field in ("'programme_id'", "'cohort_id'", "'group_id'"):
            self.assertIn(canonical_field, only_fields)

    def test_sm08_sm09_personal_review_uses_normalized_assignments_and_status(self):
        source = inspect.getsource(personal_learning_review)
        self.assertIn('curriculum.group_coaches', source)
        self.assertIn("resolve_coaches(assignments", source)
        self.assertNotIn('g.deleted_at', source)
        self.assertNotIn('m.deleted_at', source)
        coaches = [
            {'id': 1, 'uuid': 'a', 'name': 'One', 'email': 'one@example.test'},
            {'id': 2, 'uuid': 'b', 'name': 'Two', 'email': 'two@example.test'},
        ]
        resolved = personal_learning_review.resolve_coaches([
            {'coach_email': 'one@example.test'}, {'coach_email': 'two@example.test'},
        ], coaches)
        self.assertEqual([coach['id'] for coach in resolved], [1, 2])

    def test_sm10_historical_component_content_is_not_erased_by_status(self):
        source = inspect.getsource(canonical_learning.component_parts)
        self.assertIn('JOIN curriculum.components c ON c.id=p.component_ref', source)
        self.assertNotIn('c.deleted_at', source)
        self.assertNotIn(visible_child_sql('c'), source)

    def test_sm10_sm12_sm13_activity_schedule_keeps_historical_lineage(self):
        sql = student_activity_data.CURRICULUM_SCHEDULE_SQL
        self.assertIn("m.source_type='mba-legacy'", sql)
        for removed in ('c.deleted_at', 'w.deleted_at', 'c.is_programme_deleted',
                        'w.is_programme_deleted'):
            self.assertNotIn(removed, sql)

    def test_sm10_sm13_linked_recordings_use_current_status(self):
        sql = linked_recordings.REMOTE_SESSIONS_SQL
        self.assertIn(visible_child_sql('c'), sql)
        self.assertNotIn('c.deleted_at', sql)
        self.assertNotIn('c.is_programme_deleted', sql)

    def test_sm11_module_shift_reads_only_normalized_placement(self):
        source = '\n'.join(inspect.getsource(item) for item in (
            module_shift._module_row,
            module_shift._all_groups,
            module_shift._all_cohorts,
            module_shift._programme_shift_modules,
        ))
        for removed in ('m.group_name', 'm.programme_name', 'm.cohort_name',
                        'module_ids', 'is_programme_deleted', 'm.deleted_at'):
            self.assertNotIn(removed, source)
        self.assertIn('m.programme_id = %s', source)
        self.assertIn("m.group_id = ANY(%s::text[])", source)

    def test_sm14_both_target_inserts_use_canonical_identity(self):
        source = inspect.getsource(lms_alias_reconciliation)
        activity_columns = source.split('INSERT INTO "Learner".learner_activity_sources (', 1)[1].split(
            ') VALUES', 1,
        )[0]
        progress_source = inspect.getsource(lms_alias_reconciliation._insert_progress_entry)
        progress_columns = progress_source.split('INSERT INTO "Learner".learner_progress_entries (', 1)[1].split(
            ') VALUES', 1,
        )[0]
        for columns in (activity_columns, progress_columns):
            self.assertIn('learner_id', columns)
            self.assertIn('programme_id', columns)
            self.assertNotIn('enrolment_id', columns)
            self.assertNotIn('aptem_id', columns)
        self.assertIn("'identity_lineage'", source)
        self.assertIn('_lock_and_verify_identity_owners(cursor, identities)', source)

