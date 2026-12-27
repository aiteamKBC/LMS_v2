import json
import unittest
from unittest.mock import patch

from django.conf import settings

if not settings.configured:
    settings.configure(
        CACHES={
            "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
        },
        AZURE_STORAGE_ACCOUNT="source-account",
        KBC_LMS_SCHEMA_URL="https://source.test/schema",
    )

from .legacy import component, legacy_engine, quiz_definition


def row():
    return {
        "id": 1,
        "last_seen_at": "2026-12-01T00:00:00Z",
        "source_activity_title": "Source lesson",
        "source_activity_type": "reading",
        "source_position": 1,
        "source_section_ref": "section-1",
        "source_payload": {
            "learner_email": "private-person@example.test",
            "completed": True,
            "reading_text_body": "<p>Authored text</p>",
        },
        "material_payload": {"completion_records": [{"private": "learner history"}]},
        "backup_status": "available",
        "blob_container": "materials",
        "blob_name": "reading.pdf",
        "blob_account": "sourceaccount",
    }


class LegacyReadingTests(unittest.TestCase):
    def test_only_authored_material_fields_leave_the_source(self):
        result = component(row(), "legacy-course:1")
        body = json.dumps(result)
        self.assertIn("Authored text", body)
        self.assertNotIn("learner_email", body)
        self.assertNotIn("private-person", body)
        self.assertNotIn("completion_records", body)
        self.assertNotIn("learner history", body)
        self.assertEqual(result["assets"][0]["kind"], "reading")

    def test_outline_does_not_fetch_original_material_or_export_lesson_body(self):
        data = row()
        data["source_activity_type"] = "quiz"
        data["source_material_id"] = 12
        with patch("learner_api.subject_content.material_schema") as remote:
            result = component(data, "legacy-course:1", outline=True)
        remote.assert_not_called()
        self.assertNotIn("readingContent", result["settings"])
        self.assertIsNone(result["quiz_summary"])

    def test_legacy_quiz_keeps_its_original_grading_definition_and_engine(self):
        data = row()
        data["material_payload"] = {
            "quiz": {
                "quiz_id": 4,
                "maximum_score": 100,
                "passing_score": 70,
                "questions": [
                    {
                        "question_id": "q1",
                        "question_type": "single_choice",
                        "question_body": "Choose one",
                        "options": [
                            {"option_order": 1, "option_body": "A"},
                            {"option_order": 2, "option_body": "B"},
                        ],
                    }
                ],
                "solutions": [{"question_id": "q1", "correct_answer": ["A"]}],
            }
        }
        quiz = quiz_definition(data)
        self.assertEqual(quiz["engine"], legacy_engine())
        self.assertEqual(quiz["passing_grade"], 70)
        self.assertTrue(quiz["questions"][0]["answers"][0]["isCorrect"])
        self.assertEqual(quiz["original_quiz"]["questions"][0]["solution_ids"], ["1"])

    def test_missing_solutions_never_become_an_automatic_pass(self):
        data = row()
        data["material_payload"] = {
            "quiz_questions": [{"question_id": 1, "question_body": "Question"}]
        }
        self.assertIsNone(quiz_definition(data))
