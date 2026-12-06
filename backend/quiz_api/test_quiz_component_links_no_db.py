"""quiz_api.views._quiz_component_links: Postgres extracts the two settings keys
for json/jsonb columns, so the quiz list no longer parses every quiz
component's whole settings JSON in Python. Results match the old parsing
(checked against a real Postgres 16 with 3,000 large components: 1.97 s -> 0.09 s)."""
import json
from unittest import mock

from django.db import DatabaseError
from django.test import SimpleTestCase

from quiz_api import views


class FakeCursor:
    def __init__(self, rows):
        self.rows, self.sql = rows, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql.append(sql)

    def fetchall(self):
        return self.rows


class QuizComponentLinkTests(SimpleTestCase):
    def _links(self, data_type, rows):
        cursor = FakeCursor(rows)
        with mock.patch.object(views, "_curriculum_column_type", return_value=data_type), \
                mock.patch.object(views, "connection", mock.Mock(cursor=mock.Mock(return_value=cursor))):
            return list(views._quiz_component_links("components")), cursor.sql[0]

    def test_jsonb_column_lets_postgres_pick_the_keys(self):
        # Django returns json/jsonb values as text
        links, sql = self._links("jsonb", [("c1", " 12 ", '["G1", " g2 "]'), ("c2", "", None), ("c3", "13", '"x"')])
        self.assertIn("settings_json->>'linkedQuizId'", sql)
        self.assertIn("jsonb_typeof(settings_json) = 'object'", sql)
        self.assertNotIn("select id, settings_json from", sql)
        self.assertEqual(links, [("c1", "12", ["G1", " g2 "]), ("c2", "", None), ("c3", "13", "x")])

    def test_text_column_keeps_python_parsing(self):
        rows = [("c1", json.dumps({"linkedQuizId": 12, "selectedGroupNames": ["A"]})),
                ("c2", "not json"), ("c3", json.dumps([1])), ("c4", None)]
        links, sql = self._links("text", rows)
        self.assertIn("select id, settings_json from", sql)
        # invalid JSON counts as {} and non-objects are skipped, as before
        self.assertEqual(links, [("c1", "12", ["A"]), ("c2", "", None)])

    def test_counts_use_the_extracted_links(self):
        quiz = mock.Mock(id=12, programme_id="", programme="", linked_courses=1)
        with mock.patch.object(views, "_first_existing_curriculum_table", return_value="components"), \
                mock.patch.object(views, "_curriculum_column_exists", return_value=True), \
                mock.patch.object(views, "_curriculum_table_exists", return_value=False), \
                mock.patch.object(views, "_quiz_component_links",
                                  return_value=iter([("c1", "12", ["G1", "g1 ", "G2"]), ("c2", "99", ["X"])])), \
                mock.patch.object(views, "_ensure_quiz_component_links_table"), \
                mock.patch.object(views, "_ensure_quiz_course_links_table"), \
                mock.patch.object(views, "connection", mock.Mock(cursor=mock.Mock(return_value=FakeCursor([])))):
            (result,) = views._sync_quiz_assignment_counts([quiz])
        self.assertEqual(result._linked_group_count, 2)
        quiz.save.assert_not_called()  # one linked component, as before

    def test_component_read_failure_is_not_hidden(self):
        quiz = mock.Mock(id=12)
        with mock.patch.object(views, "_curriculum_column_exists", return_value=True), \
                mock.patch.object(views, "_curriculum_table_exists", return_value=False), \
                mock.patch.object(views, "_quiz_component_links", side_effect=DatabaseError("unavailable")):
            with self.assertRaises(DatabaseError):
                views._sync_quiz_assignment_counts([quiz], persist=False)
        quiz.save.assert_not_called()

    def test_changed_count_is_read_only_when_persistence_is_disabled(self):
        quiz = mock.Mock(id=12, linked_courses=9)
        with mock.patch.object(views, "_curriculum_column_exists", return_value=True), \
                mock.patch.object(views, "_curriculum_table_exists", return_value=False), \
                mock.patch.object(views, "_quiz_component_links", return_value=iter([("c1", "12", ["G1"])])), \
                mock.patch.object(views, "_ensure_quiz_component_links_table"), \
                mock.patch.object(views, "_ensure_quiz_course_links_table"), \
                mock.patch.object(views, "connection", mock.Mock(cursor=mock.Mock(return_value=FakeCursor([])))):
            (result,) = views._sync_quiz_assignment_counts([quiz], persist=False)
        self.assertEqual(result.linked_courses, 1)
        quiz.save.assert_not_called()
