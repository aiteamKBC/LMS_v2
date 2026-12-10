"""Opt-in read-only PostgreSQL regression for historical module metadata.

The test runs only against the explicitly named normalized Development
endpoint.  Both the transaction and a SQL execute wrapper reject writes; no
fixture, schema, or learner data is created or changed.
"""
import os
import re
import unittest

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
if not apps.ready:
    django.setup()

from django.conf import settings
from django.db import connections, transaction

from curriculum_api.canonical_read_sql import module_expected_otjh_sql

from .module_placement_sql import current_module_sql
from .planned_module_metadata import with_legacy_targets


RUN_TEST = os.environ.get("RUN_NORMALIZED_SCHEMA_POSTGRES_TESTS", "").strip() == "1"
EXPECTED_ENDPOINT = os.environ.get("LEARNER_NORMALIZED_SCHEMA_EXPECTED_ENDPOINT", "").strip()
EXPECTED_BRANCH = os.environ.get("LEARNER_NORMALIZED_SCHEMA_EXPECTED_BRANCH", "").strip()
WRITE_SQL = re.compile(
    r"^\s*(?:insert|update|delete|merge|create|alter|drop|truncate|grant|revoke|comment|"
    r"vacuum|reindex|cluster|refresh|call|do)\b",
    re.IGNORECASE,
)


class _ReadOnlyGuard:
    def __call__(self, execute, sql, params, many, context):
        if WRITE_SQL.match(sql or "") or re.search(
            r"\bfor\s+(?:update|share)\b", sql or "", re.IGNORECASE,
        ):
            raise AssertionError(f"Write SQL is forbidden in this regression: {(sql or '')[:120]}")
        return execute(sql, params, many, context)


@unittest.skipUnless(
    RUN_TEST and EXPECTED_ENDPOINT and EXPECTED_BRANCH,
    "Set RUN_NORMALIZED_SCHEMA_POSTGRES_TESTS=1 and the expected Development endpoint and branch.",
)
class PlannedModuleMetadataNormalizedPostgresTests(unittest.TestCase):
    def _fingerprints(self, cursor, learner_id, module_ids):
        cursor.execute(f'''SELECT m.module_catalogue_id,
            {module_expected_otjh_sql('m')} AS expected_otjh
            FROM curriculum.modules m
            WHERE m.module_catalogue_id=ANY(%s)
            ORDER BY m.module_catalogue_id''', [module_ids])
        otjh = cursor.fetchall()
        cursor.execute('''SELECT count(*),md5(coalesce(string_agg(concat_ws('|',
                mapping.id,mapping.component_id,mapping.standard_ksb_id,mapping.status),','
                ORDER BY mapping.id),''))
            FROM curriculum.ksb_component_mappings mapping
            JOIN "Learner".learner_training_plan_components plan_component
              ON plan_component.curriculum_component_id=mapping.component_id
            JOIN "Learner".learner_training_plan_weeks plan_week
              ON plan_week.id=plan_component.plan_week_id
            JOIN "Learner".learner_training_plan_modules plan_module
              ON plan_module.id=plan_week.plan_module_id
            WHERE plan_module.learner_id=%s''', [learner_id])
        ksb = cursor.fetchone()
        cursor.execute('''SELECT count(*),md5(coalesce(string_agg(concat_ws('|',
                progress.id,progress.kind,progress.module_ref,progress.component_ref,
                progress.accepted,progress.actual_seconds,progress.deleted_at),','
                ORDER BY progress.id),''))
            FROM "Learner".learner_progress_entries progress
            WHERE progress.learner_id=%s''', [learner_id])
        progress = cursor.fetchone()
        cursor.execute('''SELECT count(*),md5(coalesce(string_agg(concat_ws('|',
                history.id,history.source_system,history.source_activity_id,
                history.canonical_progress_id,history.deleted_at),',' ORDER BY history.id),''))
            FROM "Learner".learner_activity_sources history
            WHERE history.learner_id=%s''', [learner_id])
        history = cursor.fetchone()
        return {"otjh": otjh, "ksb": ksb, "progress": progress, "history": history}

    def test_reader_uses_normalized_schema_and_preserves_learner_facts(self):
        config = settings.DATABASES["enrolment"]
        self.assertEqual(str(config.get("HOST") or "").split(".")[0], EXPECTED_ENDPOINT)

        connection = connections["enrolment"]
        with transaction.atomic(using="enrolment"), connection.execute_wrapper(_ReadOnlyGuard()):
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL transaction_read_only=on")
                cursor.execute(
                    "SELECT current_database(),current_setting('neon.branch_id',true),"
                    "current_setting('transaction_read_only')"
                )
                self.assertEqual(cursor.fetchone(), ("neondb", EXPECTED_BRANCH, "on"))
                cursor.execute('''SELECT table_name,column_name FROM information_schema.columns
                    WHERE table_schema='curriculum' AND (
                      (table_name='modules' AND column_name=ANY(%s)) OR
                      (table_name='components' AND column_name=ANY(%s)))
                    ORDER BY table_name,column_name''', [
                        ["deleted_at", "deleted_via_parent", "total_otjh"],
                        ["deleted_at"],
                    ])
                self.assertEqual(cursor.fetchall(), [])

                cursor.execute('''SELECT id FROM "Learner".learners
                    WHERE enrolment_id=%s AND learner_type='commercial' ''', [285])
                self.assertEqual(cursor.fetchone(), (407,))
                learner_id = 407
                cursor.execute(f'''SELECT count(DISTINCT plan_module.id),
                        count(DISTINCT plan_week.id),count(DISTINCT plan_component.id),
                        array_agg(DISTINCT plan_module.curriculum_module_id
                                  ORDER BY plan_module.curriculum_module_id)
                    FROM "Learner".learner_training_plan_modules plan_module
                    JOIN curriculum.modules m
                      ON m.module_catalogue_id=plan_module.curriculum_module_id
                    LEFT JOIN "Learner".learner_training_plan_weeks plan_week
                      ON plan_week.plan_module_id=plan_module.id
                    LEFT JOIN "Learner".learner_training_plan_components plan_component
                      ON plan_component.plan_week_id=plan_week.id
                    WHERE plan_module.learner_id=%s AND {current_module_sql('m')}''', [learner_id])
                module_count, week_count, component_count, module_ids = cursor.fetchone()
                self.assertEqual((module_count, week_count, component_count), (3, 55, 644))

                cursor.execute('''SELECT DISTINCT course.source_course_ref,
                        course.curriculum_module_ref
                    FROM "Learner".learner_source_course_memberships membership
                    JOIN curriculum.source_courses course ON course.id=membership.source_course_id
                    WHERE membership.learner_id=%s AND membership.deleted_at IS NULL
                      AND course.deleted_at IS NULL
                      AND nullif(btrim(course.curriculum_module_ref),'') IS NOT NULL
                    ORDER BY course.source_course_ref,course.curriculum_module_ref''', [learner_id])
                subjects = [
                    {"id": f"legacy:{course_ref}", "moduleId": module_ref}
                    for course_ref, module_ref in cursor.fetchall()
                ]
                self.assertTrue(subjects)
                before = self._fingerprints(cursor, learner_id, module_ids)

            targets = with_legacy_targets(subjects, {})

            with connection.cursor() as cursor:
                after = self._fingerprints(cursor, learner_id, module_ids)

        self.assertTrue(targets)
        self.assertTrue(set(targets).issubset({subject["moduleId"] for subject in subjects}))
        self.assertTrue(all({"total_otjh", "weeks_number", "source_type"} <= set(row)
                            for row in targets.values()))
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
