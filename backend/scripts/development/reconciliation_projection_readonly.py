"""Execute selected pure production-code functions on captured rows only.

No Django setup, imports of application modules, database or network calls.
This is a bounded timing projection, not an authenticated dashboard replay.
"""
import ast
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from math import isfinite
from pathlib import Path
import re
from collections import Counter, defaultdict
from types import SimpleNamespace
from zoneinfo import ZoneInfo


def load_projection():
    root=Path(__file__).resolve().parents[2]/'learner_api'
    specifications=[
        ('retake_timing.py',{'attempt_order','selected_attempt','native_choices'}),
        ('progress_rules.py',{'progress_counts_as_achieved'}),
        ('active_users.py',{'completed_hours_value_from_progress'}),
        ('current_learning.py',{'project_current'}),
        ('monthly_log_sources.py',{'number'}),
        ('canonical_learning.py',{'recorded_seconds','is_free_course_record'}),
    ]
    namespace={'datetime':datetime,'Decimal':Decimal,'InvalidOperation':InvalidOperation,
        'json':json,'math':math,'isfinite':isfinite,'re':re,'ZoneInfo':ZoneInfo,'UK':ZoneInfo('Europe/London'),
        'GRADED_PROGRESS_KINDS':frozenset({'quiz'})}
    hashes={}
    for filename,selected in specifications:
        path=root/filename;source=path.read_text(encoding='utf-8');tree=ast.parse(source)
        definitions={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
        needed=set(selected)
        while True:
            dependencies={n.id for key in needed for n in ast.walk(definitions[key]) if isinstance(n,ast.Name)} & definitions.keys()
            if dependencies<=needed:break
            needed|=dependencies
        code=ast.Module(body=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in needed],type_ignores=[])
        exec(compile(code,str(path),'exec'),namespace)
        hashes[filename]={'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'functions':sorted(needed)}
    return namespace,hashes


def load_overall_projection():
    namespace,hashes=load_projection()
    root=Path(__file__).resolve().parents[2]/'learner_api'
    namespace.update(Counter=Counter,defaultdict=defaultdict,
        canonical=SimpleNamespace(is_free_course_record=namespace['is_free_course_record']))
    path=root/'credit_identity.py'
    # This module imports only json and declares pure identity functions/classes.
    exec(compile(path.read_text(encoding='utf-8'),str(path),'exec'),namespace)
    hashes[path.name]={'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    for filename,names in [('canonical_hours.py',{'stored_overall_allocation'}),('overall_otjh.py',{'_hours','project_overall'})]:
        path=root/filename;tree=ast.parse(path.read_text(encoding='utf-8'))
        body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
        exec(compile(ast.Module(body=body,type_ignores=[]),str(path),'exec'),namespace)
        hashes[filename]={'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'functions':sorted(names)}
    return namespace,hashes
