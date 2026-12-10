"""Unmodified function ASTs from the pre-extraction source, for tests only."""
import ast
from datetime import date
import hashlib
import json
from pathlib import Path
import re

import psycopg
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from curriculum_api.attendance.domain.live_history import (
    live_days_per_learner, merge_live_over_kbc, parse_attendance_changes,
)
from curriculum_api.attendance.infrastructure import kbc_source


def original_namespace():
    fixture = json.loads((Path(__file__).parent / 'fixtures/kbc_read_boundary.json').read_text(encoding='utf-8'))
    assert hashlib.sha256(fixture['source'].encode()).hexdigest() == fixture['sha256'] == EXPECTED_SHA256
    tree = ast.parse(fixture['source'])
    nodes = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.Assign))]
    namespace = dict(date=date, re=re, json=json, psycopg=psycopg, DatabaseError=DatabaseError,
                     JsonResponse=JsonResponse, require_GET=require_GET, require_POST=require_POST,
                     live_days_per_learner=live_days_per_learner, merge_live_over_kbc=merge_live_over_kbc,
                     parse_attendance_changes=parse_attendance_changes, dict_row=psycopg.rows.dict_row)
    namespace.update({name: getattr(kbc_source, name) for name in (
        'LINKED_TABLE', 'NEW_DATABASE', 'dict_rows', 'new_database_cursor',
        'on_new_database')})

    def learner_directory_dsn():
        # The direct KBC connection was removed; callers bind kbc_dsn instead.
        raise AssertionError('the frozen direct KBC route must not be reached')

    namespace['learner_directory_dsn'] = learner_directory_dsn
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'frozen_kbc_history', 'exec'), namespace)
    return namespace


EXPECTED_SHA256 = 'd8a852b097b793fa79391f3634b860a0554e0b3b9672b3956206fc969e320c95'
