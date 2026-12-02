"""Learning-statement validation without app startup, a database or network calls."""
import ast
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from learner_api.assignment_answer_text import MAX_TEXT_CHARS, AnswerTextError


class LearningStatementAnswerTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).with_name("reflection_ai.py")
        tree = ast.parse(source.read_text(encoding="utf-8"))
        handlers = ast.Module(body=[
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name in {"_generate_learning_statements", "_error"}
        ], type_ignores=[])
        self.statements = {
            "whatYouLearned": "Supported knowledge statement. The learner answer supports this with concrete detail about the project, the risk register and the weekly reviews with the sponsor.",
            "understood": "Supported understanding statement. The learner answer supports this with concrete detail about the project, the risk register and the weekly reviews with the sponsor.",
            "gainedSkills": "Supported skills statement. The learner answer supports this with concrete detail about the project, the risk register and the weekly reviews with the sponsor.",
        }
        self.client = Mock()
        self.client.responses.create.return_value.output_text = json.dumps(self.statements)
        self.openai_client = Mock(return_value=self.client)
        self.moderation = Mock(return_value=False)
        self.read_file = Mock(return_value='file answer ' * 60)
        scope = {
            "json": json,
            "logger": Mock(),
            "settings": SimpleNamespace(OPENAI_API_KEY="synthetic", OPENAI_REFLECTION_MODEL="mock"),
            "JsonResponse": lambda data, status=200: SimpleNamespace(data=data, status_code=status),
            "_openai_client": self.openai_client,
            "_moderation_flagged": self.moderation,
            "AnswerTextError": AnswerTextError,
            "MAX_TEXT_CHARS": MAX_TEXT_CHARS,
            "read_assignment_answer_file": self.read_file,
        }
        exec(compile(handlers, str(source), "exec"), scope)
        self.generate = scope["_generate_learning_statements"]

    def request(self, answer):
        return self.generate(SimpleNamespace(body=json.dumps({"text": answer}).encode("utf-8")))

    def request_file(self, file_id='file-1'):
        return self.generate(SimpleNamespace(body=json.dumps({
            'answerFileId': file_id, 'learnerKind': 'apprenticeship',
            'learnerId': 'learner-1', 'activityId': 'activity-1',
        }).encode('utf-8')))

    def test_file_answer_is_read_server_side_and_sent_to_generation(self):
        response = self.request_file()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['answerText'], 'file answer ' * 60)
        self.assertEqual({key: response.data[key] for key in self.statements}, self.statements)
        self.read_file.assert_called_once_with('apprenticeship', 'learner-1', 'activity-1', 'file-1')
        self.assertEqual(self.client.responses.create.call_args.kwargs['input'][1]['content'], 'file answer ' * 60)

    def test_generation_requests_distinct_meanings_for_the_three_fields(self):
        self.request('learning ' * 120)
        instructions = self.client.responses.create.call_args.kwargs['input'][0]['content']
        self.assertIn('For whatYouLearned, start with "I learned"', instructions)
        self.assertIn('For understood, start with "I understood"', instructions)
        self.assertIn('For gainedSkills, start with "I gained skills in"', instructions)
        self.assertIn('do not copy the same sentence into multiple fields', instructions)

    def test_empty_model_result_reports_insufficient_detail_instead_of_success(self):
        self.client.responses.create.return_value.output_text = json.dumps({key: '' for key in self.statements})
        response = self.request_file()
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.data['code'], 'insufficient_learning_detail')
        self.assertEqual(response.data['answerText'], 'file answer ' * 60)

    def test_unreadable_file_returns_error_without_calling_ai(self):
        self.read_file.side_effect = AnswerTextError('The file has no readable text.')
        response = self.request_file()
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.data['code'], 'answer_file_unreadable')
        self.openai_client.assert_not_called()

    def test_short_file_text_does_not_generate_statements(self):
        self.read_file.return_value = 'short answer'
        response = self.request_file()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'invalid_answer')
        self.assertEqual(response.data['answerText'], 'short answer')
        self.openai_client.assert_not_called()

    def test_file_text_is_returned_when_ai_is_unavailable(self):
        self.openai_client.return_value = None
        response = self.request_file()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data['answerText'], 'file answer ' * 60)

    def test_fewer_than_120_words_are_rejected_even_when_text_is_long(self):
        for answer in ("", "word " * 119, ("x" * 200 + " ") * 119):
            with self.subTest(words=len(answer.split())):
                response = self.request(answer)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data, {
                    "error": "Write at least 120 words before generating learning statements.",
                    "code": "invalid_answer",
                })
        self.openai_client.assert_not_called()
        self.moderation.assert_not_called()

    def test_exactly_120_words_are_accepted_with_mixed_whitespace(self):
        answer = " \n" + "word\tword\nword " * 40
        response = self.request(answer)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {**self.statements, 'shortFields': []})
        sent = self.client.responses.create.call_args.kwargs["input"][1]["content"]
        self.assertEqual(sent, answer.strip())

    def test_long_answers_reach_generation_in_full(self):
        for answer in ("word " * 4000 + "x", "learning " * 11000):
            with self.subTest(characters=len(answer)):
                response = self.request(answer)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data, {**self.statements, 'shortFields': []})
                sent = self.client.responses.create.call_args.kwargs["input"][1]["content"]
                self.assertEqual(sent, answer.strip())
                self.moderation.assert_any_call(self.client, answer.strip())

    def test_long_answers_still_require_moderation(self):
        self.moderation.return_value = True
        response = self.request("learning " * 11000)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.data["code"], "inappropriate_content")
        self.client.responses.create.assert_not_called()

    def test_answers_over_the_limit_are_refused_before_any_ai_call(self):
        response = self.request("word " * 20001)
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.data["code"], "text_too_long")
        self.moderation.assert_not_called()
        self.client.responses.create.assert_not_called()

    def test_short_statements_are_flagged_and_repeated_ones_cleared(self):
        self.client.responses.create.return_value.output_text = json.dumps({
            "whatYouLearned": "I learned that risks matter.",
            "understood": "I learned  that risks MATTER.",
            "gainedSkills": self.statements["gainedSkills"],
        })
        response = self.request("word " * 130)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["understood"], "")
        self.assertEqual(response.data["shortFields"], ["whatYouLearned"])


if __name__ == "__main__":
    unittest.main()
