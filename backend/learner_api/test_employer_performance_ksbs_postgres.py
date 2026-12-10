"""Opt-in read-only PostgreSQL regression for Employer Performance KSBs.

This test targets the explicitly named normalized Development endpoint.  The
transaction and execute wrapper reject writes; no fixture, schema, or learner
data is created or changed.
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

from curriculum_api.source_activity_ksbs import relation as source_activity_ksbs_relation

from . import journal_sources
from .dashboard_metrics import point_codes
from .my_learning_ksbs import read_catalogue_ksb_mappings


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
class EmployerPerformanceKsbNormalizedPostgresTests(unittest.TestCase):
    def test_reader_uses_canonical_relations_and_preserves_mapping_precedence(self):
        endpoint = str(settings.DATABASES["enrolment"].get("HOST") or "").split(".")[0]
        self.assertIn(endpoint, {EXPECTED_ENDPOINT, f"{EXPECTED_ENDPOINT}-pooler"})

        connection = connections["enrolment"]
        source_ksbs = source_activity_ksbs_relation("activity.id")
        learner_ksbs = journal_sources.table("learner_activity_ksbs")
        self.assertIn("curriculum.ksb_source_activity_mappings", source_ksbs)
        self.assertIn('"Learner".ksb_learner_activity_mappings', learner_ksbs)

        with transaction.atomic(using="enrolment"), connection.execute_wrapper(_ReadOnlyGuard()):
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL transaction_read_only=on")
                cursor.execute(
                    "SELECT current_database(),current_setting('neon.branch_id',true),"
                    "current_setting('transaction_read_only')"
                )
                self.assertEqual(cursor.fetchone(), ("neondb", EXPECTED_BRANCH, "on"))
                cursor.execute('''SELECT
                    to_regclass('curriculum.source_activity_ksbs') IS NULL,
                    to_regclass('"Learner".learner_activity_ksbs') IS NULL,
                    to_regclass('curriculum.ksb_source_activity_mappings') IS NOT NULL,
                    to_regclass('"Learner".ksb_learner_activity_mappings') IS NOT NULL''')
                self.assertEqual(cursor.fetchone(), (True, True, True, True))
                cursor.execute(f'''
                    SELECT membership.learner_id,course.source_course_ref,
                        activity.source_activity_id,
                        coalesce(CASE WHEN learner_mapping.source_preference='learner'
                                      THEN learner_mapping.ksbs ELSE source_mapping.ksbs END,
                                 historical.raw #> '{{live_lms_component,ksbs}}') AS mappings
                    FROM "Learner".learner_source_course_memberships membership
                    JOIN "Learner".learners learner ON learner.id=membership.learner_id
                    JOIN curriculum.source_courses course ON course.id=membership.source_course_id
                    JOIN curriculum.source_activities activity ON activity.source_course_id=course.id
                    CROSS JOIN LATERAL (SELECT coalesce(CASE
                        WHEN activity.source_payload->>'activity_id' ~ '^[1-9][0-9]*$'
                        THEN (activity.source_payload->>'activity_id')::bigint END,
                        activity.source_material_id) AS activity_id) origin
                    LEFT JOIN LATERAL {source_ksbs} source_mapping
                        ON source_mapping.activity_id=origin.activity_id
                    LEFT JOIN {learner_ksbs} learner_mapping
                        ON learner_mapping.activity_id=origin.activity_id
                       AND learner_mapping.aptem_id=learner.aptem_id
                    LEFT JOIN "Last_audit".activities historical
                        ON historical.activity_id=origin.activity_id
                    WHERE membership.deleted_at IS NULL AND course.deleted_at IS NULL
                      AND activity.deleted_at IS NULL
                      AND course.source_system='old_lms' AND activity.source_system='old_lms'
                      AND coalesce(CASE WHEN learner_mapping.source_preference='learner'
                                        THEN learner_mapping.ksbs ELSE source_mapping.ksbs END,
                                   historical.raw #> '{{live_lms_component,ksbs}}') IS NOT NULL
                    ORDER BY membership.learner_id,course.source_course_ref,activity.source_activity_id
                    LIMIT 1''')
                fixture = cursor.fetchone()

            self.assertIsNotNone(fixture, "No normalized Employer Performance KSB fixture was found.")
            learner_id, course_ref, activity_id, mappings = fixture
            expected = point_codes(mappings)
            actual = read_catalogue_ksb_mappings(
                {"id": learner_id},
                [{"source_course_ref": course_ref, "source_activity_id": activity_id}],
            )

        self.assertEqual(actual, {f"catalogue:{course_ref}:{activity_id}": expected})


if __name__ == "__main__":
    unittest.main()
