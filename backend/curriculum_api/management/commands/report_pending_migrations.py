"""Log one line saying whether the database is behind this release's migrations.

Deploys don't run migrations, so a release can go live while its migrations
are still unapplied (e.g. learner_api 0028 in Nov 2026 broke the employer
pages until applied by hand). The web container runs this once at start-up
(docker-entrypoint.sh); a CloudWatch metric filter on ``PENDING_MIGRATIONS``
raises an alarm. It never applies anything and always exits 0.
"""
import json

from django.core.management.base import BaseCommand
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.migrations.executor import MigrationExecutor


def pending_migrations(alias=DEFAULT_DB_ALIAS):
    executor = MigrationExecutor(connections[alias])
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [f'{migration.app_label}.{migration.name}' for migration, backwards in plan if not backwards]


class Command(BaseCommand):
    help = 'Log whether any migrations in this release are unapplied (read-only).'

    def handle(self, *args, **options):
        try:
            pending = pending_migrations()
        except Exception as error:  # never block or crash the container
            self.stdout.write('MIGRATION_CHECK_FAILED ' + json.dumps({'error': type(error).__name__}))
            return
        finally:
            connections.close_all()
        if pending:
            self.stdout.write('PENDING_MIGRATIONS ' + json.dumps({'count': len(pending), 'migrations': pending}))
        else:
            self.stdout.write('MIGRATIONS_UP_TO_DATE')
