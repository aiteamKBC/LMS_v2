"""Every literal ORM lookup in application code must name a real model field.

The identity normalisation renamed fields (``learner_id`` ->
``learner_profile_id`` / ``enrolment_id``) and moved placement names off the
learner rows. Attribute aliases keep ``obj.learner_id`` working, but Django has
no alias for query keywords, so ``filter(learner_id=...)`` or
``only("programme")`` raises FieldError, and only on the live request: mocked
querysets in unit tests accept any name. This test resolves each literal lookup
against the model's own ``_meta`` without a database.
"""
import ast
import collections
import os

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist
from django.test import SimpleTestCase

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

KW_METHODS = {'filter', 'exclude', 'get', 'get_or_create', 'update_or_create', 'update', 'create'}
STR_METHODS = {'order_by', 'values', 'values_list', 'prefetch_related', 'select_related', 'only', 'defer'}
CHAIN = KW_METHODS | STR_METHODS | {
    'all', 'none', 'using', 'select_for_update', 'annotate', 'alias', 'reverse', 'db_manager', 'distinct',
}
MANAGERS = {'objects', 'all_objects', 'all_learners', '_base_manager', '_default_manager'}
NOT_LOOKUPS = {'defaults', 'create_defaults', 'flat', 'named'}
SKIP_DIRS = {'migrations', 'node_modules', '__pycache__', 'venv', '.venv', 'env', 'scripts', 'tests'}

# Known, reported, and waiting on a decision. Remove an entry when it is fixed;
# never add one to make this test pass.
KNOWN = {
    # Audit import writes a programme *name*; placement now lives on the profile.
    ('learner_api/management/commands/import_audit_learners.py', 'programme'),
    # Platform admin "add learner record": placement has nowhere to go before
    # the learner has a profile (decision pending with the owner).
    ('login/learner_enrolment.py', 'programme'),
    ('login/learner_enrolment.py', 'cohort'),
    ('login/learner_enrolment.py', 'group'),
    # One-off Advanced Admin linking command and a manual Postgres check script.
    ('login/management/commands/link_advanced_admin_learners.py', 'programme'),
    ('login/management/commands/link_advanced_admin_learners.py', 'cohort'),
    ('login/management/commands/link_advanced_admin_learners.py', 'group'),
    ('login/management/commands/link_advanced_admin_learners.py', 'group_name'),
    ('login/management/commands/link_advanced_admin_learners.py', 'learning_plan'),
    ('mobile_comms/check_postgres.py', 'cohort'),
}


def _models_by_name():
    found = collections.defaultdict(list)
    for model in apps.get_models():
        found[model.__name__].append(model)
    return {name: models[0] for name, models in found.items() if len(models) == 1}


def _model_of(node, models, annotated):
    while isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr in ('annotate', 'alias'):
            annotated.update(k.arg for k in node.keywords if k.arg)
        if node.func.attr not in CHAIN:
            return None
        node = node.func.value
    if isinstance(node, ast.Attribute) and node.attr in MANAGERS and isinstance(node.value, ast.Name):
        return models.get(node.value.id)
    return None


def _problem(model, lookup, *, relations_only, creating, annotated):
    lookup = lookup.lstrip('-?')
    parts = lookup.split('__')
    if not lookup or parts[0] in annotated or parts[0] == 'pk':
        return None
    current = model
    for index, part in enumerate(parts):
        try:
            field = current._meta.get_field(part)
        except FieldDoesNotExist:
            if index > 0 and not relations_only:
                return None  # a transform or lookup suffix such as iexact
            attribute = getattr(current, part, None)
            if creating and isinstance(attribute, property) and attribute.fset is not None:
                return None  # Model.__init__ assigns settable properties
            return part
        if field.related_model is None:
            return part if relations_only and index < len(parts) - 1 else None
        current = field.related_model
    return None


def scan():
    models = _models_by_name()
    for dirpath, dirnames, filenames in os.walk(BACKEND):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for filename in filenames:
            if not filename.endswith('.py') or 'test' in filename:
                continue
            path = os.path.join(dirpath, filename)
            relative = os.path.relpath(path, BACKEND).replace(os.sep, '/')
            with open(path, encoding='utf-8-sig') as handle:
                try:
                    tree = ast.parse(handle.read())
                except SyntaxError:
                    continue
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                    continue
                method = node.func.attr
                if method not in KW_METHODS | STR_METHODS:
                    continue
                annotated = set()
                model = _model_of(node.func.value, models, annotated)
                if model is None:
                    continue
                if method in KW_METHODS:
                    lookups = [k.arg for k in node.keywords if k.arg and k.arg not in NOT_LOOKUPS]
                else:
                    lookups = [a.value for a in node.args
                               if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                for lookup in lookups:
                    bad = _problem(model, lookup,
                                   relations_only=method in ('prefetch_related', 'select_related'),
                                   creating=method == 'create', annotated=annotated)
                    if bad:
                        yield relative, node.lineno, method, lookup, model.__name__, bad


class OrmLookupNamesTests(SimpleTestCase):
    def test_every_literal_lookup_names_a_real_field(self):
        found = list(scan())
        unexpected = [f for f in found if (f[0], f[5]) not in KNOWN]
        self.assertEqual(unexpected, [], '\n'.join(
            f'{path}:{line} .{method}({lookup!r}) -> {model} has no field {bad!r}'
            for path, line, method, lookup, model, bad in unexpected))

    def test_known_entries_are_still_present(self):
        # A fixed entry must leave KNOWN, so the list never hides a regression.
        still_open = {(f[0], f[5]) for f in scan()}
        self.assertEqual(sorted(KNOWN - still_open), [])
