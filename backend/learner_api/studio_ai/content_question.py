"""Shared teaching-intent precedence; never grants access to content or data."""
import json
from pathlib import Path
import re

# Backend images contain this package, not the frontend source tree. Keep this
# packaged contract in sync with the frontend's contentQuestionPatterns.json.
PATTERNS = json.loads(Path(__file__).with_name('content_question_patterns.json').read_text(encoding='utf-8'))


def is_content_question(text):
    return bool(re.search(PATTERNS['context'], text, re.I)
        and re.search(PATTERNS['question'], text, re.I)
        and not re.search(PATTERNS['learnerRequest'], text, re.I))
