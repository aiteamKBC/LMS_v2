"""Authored work requirements with independent SELECTs and no learner queries."""

import copy
import re
import unittest
from unittest.mock import patch

from . import work
from .live import learner_assets, render_component
from .test_inventory_no_db import CONFIG


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def __iter__(self):
        return iter(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None


class Connection:
    def __init__(
        self,
        *,
        standard_ref="",
        standard_version="",
        mappings=None,
        standard=None,
    ):
        self.standard_ref = standard_ref
        self.standard_version = standard_version
        self.mappings = mappings or []
        self.standard = standard or []
        self.sql = []

    def execute(self, query, params):
        assert query.strip().upper().startswith("SELECT")
        assert not re.search(
            r"\b(?:learner|student|enrolment|evidence_files|learning_reflection_submissions)\b",
            query,
            re.IGNORECASE,
        )
        self.sql.append(query)
        if "FROM curriculum.ksb_component_mappings" in query:
            return Rows(self.mappings)
        if "FROM curriculum.programmes" in query:
            return Rows(
                [{"standard_ref": self.standard_ref, "standard_version": self.standard_version}]
                if self.standard_ref and self.standard_version
                else []
            )
        if "FROM curriculum.ksb_standard_definitions" in query:
            return Rows(self.standard)
        raise AssertionError("Unexpected SQL")


class WorkRequirementsTests(unittest.TestCase):
    def setUp(self):
        self.module = {"id": "m1", "programme_id": "p1", "programme_name": "Programme"}

    def test_component_mappings_union_with_the_programmes_exact_standard_version(self):
        conn = Connection(
            standard_ref="ST123",
            standard_version="1.0",
            standard=[{"code": "1", "type": "Knowledge", "description": "Standard"}],
        )
        rows = work.ksb_items(
            conn, self.module, {"id": "c1", "ksb_mappings": [{"code": "S1"}]}
        )
        self.assertEqual({r["code"] for r in rows}, {"K1", "S1"})
        self.assertFalse(any("ksb_profiles" in sql or "standard_ksbs" in sql for sql in conn.sql))
        self.assertTrue(all("programme_id=%s" in sql for sql in conn.sql if "curriculum.programmes" in sql))

    def test_standard_and_component_table_fallback_use_only_authored_curriculum(self):
        conn = Connection(
            standard_ref="ST123",
            standard_version="1.0",
            standard=[{"code": "K2", "description": "Standard"}],
            mappings=[{"code": "S2"}],
        )
        rows = work.ksb_items(conn, self.module, {"id": "c1"})
        self.assertEqual({r["code"] for r in rows}, {"K2", "S2"})

    def test_module_mappings_are_used_when_the_programme_has_no_standard(self):
        conn = Connection(mappings=[{"code": "S2"}])
        rows = work.ksb_items(conn, self.module, {"id": "c1"})
        self.assertEqual({r["code"] for r in rows}, {"S2"})

    def test_a_module_without_a_programme_never_reads_a_standard(self):
        conn = Connection(standard=[{"code": "K3"}], mappings=[{"code": "S3"}])
        rows = work.ksb_items(conn, {"id": "m1"}, {"id": "c1"})
        self.assertEqual({r["code"] for r in rows}, {"S3"})
        self.assertFalse(any("curriculum.programmes" in sql for sql in conn.sql))

    def test_topics_keep_authored_ids_and_resources_are_resolved_to_asset_ids(self):
        settings = {
            "assignmentTopics": [
                {"id": "1", "question": ""},
                {
                    "id": "3",
                    "name": "Topic three",
                    "question": "Explain the change",
                    "privateLearner": "excluded",
                    "resources": [
                        {
                            "url": "https://drive.google.com/file/d/lesson/view",
                            "fileName": "Source brief",
                        }
                    ],
                },
            ]
        }
        assets = learner_assets(settings, "assignment")
        self.assertEqual(len(assets), 1)
        component = {
            "id": "c1",
            "settings": settings,
            "ksb_mappings": [{"code": "K1"}],
            "assets": assets,
        }
        result = work.requirements(Connection(), self.module, component)
        self.assertEqual([t["id"] for t in result["topics"]], ["3"])
        self.assertEqual(result["topics"][0]["resources"][0]["id"], assets[0]["id"])
        self.assertNotIn("privateLearner", str(result))
        self.assertNotIn("https://", str(result["topics"]))
        self.assertFalse(result["official_otjh_awarded"])

    def test_reflection_prompt_is_available_on_activity_without_full_outline_text(self):
        row = {
            "id": "c1",
            "type": "reading",
            "settings_json": {},
            "description": "Read",
            "reflection_question": "What did you learn?",
            "ksb_mappings": [],
        }
        detail = render_component(copy.deepcopy(row))
        self.assertEqual(detail["settings"]["reflectionPrompt"], "What did you learn?")
        outline = render_component(copy.deepcopy(row), outline=True)
        self.assertNotIn("reflection_question", outline)
        self.assertNotIn("reflectionPrompt", outline["settings"])

    def test_engine_covers_the_actual_monthly_hours_calendar_and_topic_rules(self):
        self.assertRegex(work.engine(), r"^apprentice-monthly-v1:[a-f0-9]{64}$")
        self.assertEqual(
            set(work.POLICY_NODES),
            {
                "monthly_assignment.py",
                "assignment_hours.py",
                "booking_calendar.py",
                "assignment_topics.py",
            },
        )

    def test_activity_routes_work_requirements_through_its_readonly_connection(self):
        from contextlib import contextmanager

        from .live import activity

        conn = Connection()

        @contextmanager
        def connection():
            yield conn

        row = {
            "id": "c1",
            "module_catalogue_id": "m1",
            "type": "assignment",
            "settings_json": {},
            "description": "Assignment",
        }
        with (
            patch("content_export.live.allowed"),
            patch("content_export.live.source_connection", connection),
            patch("content_export.live.module_row", return_value=self.module),
            patch("content_export.live.components", return_value=[row]),
        ):
            result = activity(CONFIG, "m1", "c1")["payload"]
        self.assertTrue(result["work_requirements"]["engine"])
        self.assertEqual(result["work_requirements"]["topics"][0]["id"], "1")
