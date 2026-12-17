"""Reading document regressions with synthetic settings; no .env, DB or network.

Uses the existing hermetic runner's application registration and I/O guards.
SQLite is declared solely for tests that assert isolation; connections remain
forbidden and no database, tables, migrations or application hooks are run.
"""
from pathlib import Path
import sys

runner = Path(__file__).with_name('test_studio_ai_no_db.py')
source = runner.read_text(encoding='utf-8').replace(
    "{'ENGINE': 'django.db.backends.dummy'}", "{'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}")
sys.argv = [str(runner), *(sys.argv[1:] or [
    'learner_api.test_reading_document_identity_no_db',
    'learner_api.test_reading_workspaces_no_db',
    'login.tests_file_access',
])]
exec(compile(source, str(runner), 'exec'), {'__file__': str(runner), '__name__': '__main__'})
