"""Run local follow-up checks with private SQLite and external I/O forbidden.

From the repository root:
backend/.venv/Scripts/python.exe -B backend/coach_api/tests_support/run_review_followup.py
Optional arguments select existing regression suites under the same guards.
"""
import os
from pathlib import Path
import socket
import sys
import unittest
from contextlib import ExitStack
from unittest.mock import patch


def main():
    labels = sys.argv[1:] or ['coach_api.test_review_followup']
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_coaching_recordings_test'
    sys.argv = [sys.argv[0], 'shell']
    from django.conf import settings
    if any(value['ENGINE'] != 'django.db.backends.sqlite3' for value in settings.DATABASES.values()):
        raise RuntimeError('Only isolated SQLite aliases are permitted.')
    for value in settings.DATABASES.values():
        value['NAME'] = ':memory:'
    settings.INSTALLED_APPS = [app for app in settings.INSTALLED_APPS if app != 'daphne']
    settings.DATABASE_ROUTERS = []

    def blocked(*args, **kwargs):
        raise AssertionError('External network access is forbidden.')

    with ExitStack() as guards:
        for method in ('connect', 'connect_ex'):
            guards.enter_context(patch.object(socket.socket, method, blocked))
        guards.enter_context(patch.object(socket, 'create_connection', blocked))
        import django
        django.setup()
        from django.apps import apps
        from django.db import connection, connections
        from django.test.utils import setup_test_environment, teardown_test_environment
        from coach_api.models import (CoachCalendarEvent, ImportedReviewInstance, MigratedReviewSignature,
            MigratedReviewDocument, MigratedReviewRevision, ReviewSourceReconciliation)
        if any(conn.vendor != 'sqlite' or conn.settings_dict['NAME'] != ':memory:' for conn in connections.all()):
            raise RuntimeError('The test database must be private and in memory.')
        # SQLite cannot express foreign keys across PostgreSQL schemas. Give
        # the real models local table names in this disposable process only.
        for model in apps.get_models():
            if '"."' in model._meta.db_table:
                guards.enter_context(patch.object(model._meta, 'db_table',
                    'followup_test_' + model._meta.db_table.replace('"."', '_').replace('"', '')))
        from learner_api.models import PlacementCoach, LearnerProfile
        def canonical_coach_sql(alias='l', attribute='email', using='default'):
            if attribute not in {'name', 'email'}:
                raise ValueError('Unknown coach attribute.')
            table = connection.ops.quote_name(PlacementCoach._meta.db_table)
            return f'(SELECT c.{attribute} FROM {table} c WHERE c.id={alias}.coach_id)'
        guards.enter_context(patch('learner_api.learner_coach_columns.learner_coach_sql', canonical_coach_sql))
        # Provision only the synthetic feature models and their FK parents.
        created = set()
        def create(model, editor):
            if model._meta.db_table in created:
                return
            created.add(model._meta.db_table)
            for field in model._meta.local_fields:
                if field.is_relation and field.related_model:
                    create(field.related_model, editor)
            editor.create_model(model)
        with connection.schema_editor() as editor:
            for model in (LearnerProfile, CoachCalendarEvent, ImportedReviewInstance, MigratedReviewSignature,
                          MigratedReviewDocument, MigratedReviewRevision, ReviewSourceReconciliation):
                create(model, editor)
        setup_test_environment()
        try:
            result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromNames(labels))
        finally:
            teardown_test_environment()
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
