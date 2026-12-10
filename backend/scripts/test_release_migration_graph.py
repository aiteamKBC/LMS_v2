"""Check the complete source migration graph without loading database settings.

Run from the repository root:
backend/.venv/Scripts/python.exe backend/scripts/test_release_migration_graph.py
"""
import importlib
from pathlib import Path
import sys
import unittest


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from django.apps import AppConfig
    from django.conf import settings

    if settings.configured:
        raise RuntimeError('Run in a fresh process without application settings.')
    project_apps = (
        'learner_api', 'login', 'enrolment_api', 'quiz_api', 'curriculum_api',
        'coach_api', 'engagement_api', 'system_audit', 'progress_reviews_api',
        'read_models', 'chat', 'knowledge_base', 'old_otjh', 'mcp_api',
        'qms_api', 'integrations', 'mobile_comms', 'audit_api', 'manual_audit_api',
    )
    settings.configure(
        SECRET_KEY='source-graph-test-only',
        USE_TZ=True,
        DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
        DATABASES={'default': {'ENGINE': 'django.db.backends.dummy'}},
        INSTALLED_APPS=[
            'django.contrib.auth', 'django.contrib.contenttypes',
            'django.contrib.sessions', 'django.contrib.messages',
            'django.contrib.admin.apps.SimpleAdminConfig',
            # Load real models/migrations without ready-hook background workers.
            *[AppConfig(name, importlib.import_module(name)) for name in project_apps],
        ],
    )
    import django
    django.setup()
    suite = unittest.defaultTestLoader.loadTestsFromName('quiz_api.test_release_migration_graph')
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return int(not result.wasSuccessful() or bool(result.skipped))


if __name__ == '__main__':
    raise SystemExit(main())
