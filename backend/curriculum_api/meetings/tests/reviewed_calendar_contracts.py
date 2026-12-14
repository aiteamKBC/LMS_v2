"""Reviewed calendar ports from immutable Main, not from the extracted owners.

The original extraction snapshots remain frozen. Main's restore alignment,
confirmed-session dates, optional staff holiday notices and private responses
are intentional additions with existing callers. Dev keeps the extracted
architecture and the canonical module calendar (including archived cohorts).
"""
import ast
import hashlib
import json
from pathlib import Path

from curriculum_api.meetings.tests.approved_dev_contracts import reference_source as dev_reference_source
from curriculum_api.meetings.tests.policy_composition_oracle import SNAPSHOT

REFERENCE_PATH = Path(__file__).parent / 'fixtures/reviewed_calendar_main_5ce5d86.json'
REFERENCE_BYTES = REFERENCE_PATH.read_bytes().replace(b'\r\n', b'\n')
if hashlib.sha256(REFERENCE_BYTES).hexdigest() != 'f51dda6bab57576a6b06f2140fee1e9cefc3d6dffc9c231ff42fe6f057703a7a':
    raise AssertionError('Reviewed upstream calendar reference changed')
REFERENCE = json.loads(REFERENCE_BYTES)

# Exact function-local dependencies, in AST traversal order. No new module-level
# runtime dependency is allowed; the suite also imports each owner in isolation.
REVIEWED_IMPORTS = {
    'meetings.api.calendar': (
        'from django.utils.cache import patch_vary_headers',
        'from curriculum_api.holiday_invitation_notice import staff_notice_allowed',
    ),
    'meetings.application.calendar_status': (
        'from curriculum_api.holiday_invitation_notice import module_holiday_invitation_notice',
    ),
    'meetings.application.shared_delivery': (
        'from datetime import date as calendar_date',
    ),
}


def reference_source(name, historical):
    source = REFERENCE['functions'].get(name)
    if source is None:
        return dev_reference_source(name, historical)
    if name == 'curriculum_teams_meeting_summary':
        # Preserve Dev's repaired punctuation in this docstring only.
        node = ast.parse(source).body[0]
        docstring = node.body[0].value
        if isinstance(docstring, ast.Constant) and isinstance(docstring.value, str):
            docstring.value = docstring.value.replace('\ufffd', '\u2014')
        return ast.unparse(node)
    return source


def assert_owner_imports(test, tree, owner):
    expected = SNAPSHOT['owner_imports'].get(owner, []) + [
        ast.dump(ast.parse(source).body[0]) for source in REVIEWED_IMPORTS.get(owner, ())
    ]
    test.assertEqual(
        [ast.dump(node) for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))],
        expected,
    )
