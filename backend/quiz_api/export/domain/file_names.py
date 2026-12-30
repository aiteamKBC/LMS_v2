"""Download file names for an exported quiz; no I/O.

Moved from quiz_api/views.py unchanged.
"""
import re
from pathlib import Path


def _safe_download_name(quiz, extension):
    base_name = Path(quiz.file_name or "").stem or quiz.title or f"quiz-{quiz.id}"
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", base_name).strip(".-") or f"quiz-{quiz.id}"
    return f"{safe_name}.{extension}"
