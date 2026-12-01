"""Stable public component identity for plan quizzes without a component ID."""

import hashlib
import json


def standalone_quiz_component_id(module_id, week_id, quiz_id):
    identity = json.dumps([module_id, week_id, quiz_id], separators=(",", ":"))
    return "mobile-quiz-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()
