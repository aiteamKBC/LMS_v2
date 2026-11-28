"""Execute the frozen original read handlers, never a rewritten policy oracle."""
import ast
from datetime import date, datetime, time
import hashlib
import json
from pathlib import Path

from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET


def original_handlers(reader):
    fixture = json.loads((Path(__file__).parent / 'fixtures/live_register_read_boundary.json').read_text(encoding='utf-8'))
    assert hashlib.sha256(fixture['source'].encode()).hexdigest() == EXPECTED_SHA256 == fixture['sha256']
    tree = ast.parse(fixture['source'])
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    assert {node.name for node in functions} == {
        '_local_date', '_parse_request', '_parse_month_request', '_aptem_ids_by_profile',
        'bulk_attendance_live_day_records', 'bulk_attendance_live_month_records',
    }
    namespace = dict(date=date, datetime=datetime, time=time, DatabaseError=DatabaseError,
                     JsonResponse=JsonResponse, require_GET=require_GET)
    for name in ('router', 'timezone', 'INACTIVE_STATUSES', 'LiveSession', 'LiveSessionOccurrence',
                 'LiveSessionLearnerAttendance', 'ModuleAuthoringModule', 'instant',
                 'aptem_ids_by_profile', 'saved_parallel_links', 'apply_recorded_outcomes'):
        namespace[name] = getattr(reader, name)
    # Only original function definitions are compiled; no body/decorator rewrites.
    exec(compile(ast.Module(body=functions, type_ignores=[]), 'frozen_live_register_reads', 'exec'), namespace)
    return namespace


EXPECTED_SHA256 = 'f990374d67b3ebc17c2a2eb2086ec741a3f4b2982a5631d903b0476c28c54eba'
