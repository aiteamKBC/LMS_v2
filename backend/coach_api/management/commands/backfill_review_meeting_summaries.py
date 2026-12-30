"""Add Meeting Summary to MCM/PR masters and unsigned working copies."""
import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction

from curriculum_api.meeting_summary_repair import repair


class Command(BaseCommand):
    help = 'Audit or repair MCM/PR Meeting Summary coverage without changing signed forms or answers.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--database-name', help='Required with --apply; must match the configured default database.')

    def handle(self, *args, **options):
        connection = connections['default']
        if connection.vendor != 'postgresql':
            raise CommandError('This data repair requires PostgreSQL.')
        with transaction.atomic(using='default'), connection.cursor() as cursor:
            if not options['apply']:
                cursor.execute('SET TRANSACTION READ ONLY')
            cursor.execute('SELECT current_database()')
            database = cursor.fetchone()[0]
            if options['apply'] and options['database_name'] != database:
                raise CommandError('Supply the verified target database name with --database-name before applying.')
            cursor.execute("SET LOCAL lock_timeout = '5s'")
            cursor.execute("SET LOCAL statement_timeout = '30s'")
            result = repair(cursor, apply=options['apply'])
        if options['apply']:
            from curriculum_api.catalogue.api.cache_lifecycle import invalidate_curriculum_cache
            invalidate_curriculum_cache()
        self.stdout.write(json.dumps({'database': database, 'applied': options['apply'], 'counts': result}, sort_keys=True))
