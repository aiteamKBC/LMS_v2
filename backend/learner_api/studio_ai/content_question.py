"""Shared teaching-intent precedence; never grants access to content or data."""
import json
from pathlib import Path
import re

PATTERNS = json.loads((Path(__file__).resolve().parents[3] /
    'frontend/src/features/studio/ai/contentQuestionPatterns.json').read_text(encoding='utf-8'))


def is_content_question(text):
    return bool(re.search(PATTERNS['context'], text, re.I)
        and re.search(PATTERNS['question'], text, re.I)
        and not re.search(PATTERNS['learnerRequest'], text, re.I))
