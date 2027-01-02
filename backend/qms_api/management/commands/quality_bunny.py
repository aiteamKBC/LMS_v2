"""Explicit operator checks. No uploads, workers, writes or migrations."""
import os

import psycopg

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, DatabaseError

from qms_api.quality_stream.backend import require_stream_schema
from qms_api.quality_stream.client import BunnyClient, COLLECTIONS, StreamError


class Command(BaseCommand):
    help = 'Inspect Quality Hub Bunny configuration. Network and database checks are opt-in.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--collections', action='store_true',
                            help='Read and verify the five existing collections in library 857938.')
        parser.add_argument('--schema', action='store_true',
                            help='Read PostgreSQL metadata to check the delivery schema.')

    def handle(self, *args, **options):
        try:
            if options['schema']:
                db = connections['default']
                if db.vendor != 'postgresql':
                    raise CommandError('Quality Hub video storage requires PostgreSQL.')
                db.ensure_connection()
                require_stream_schema(db.connection)
                self.stdout.write('Quality Hub video schema objects found.')
            if not options['collections'] and options['schema']:
                return
            if options['collections'] and getattr(settings, 'INTEGRATIONS_TEST_MODE', True):
                raise CommandError('External Bunny checks are disabled in integration test mode.')
            client = BunnyClient.from_env()
            try:
                state = 'on' if os.environ.get('QUALITY_HUB_BUNNY_UPLOADS_ENABLED') == 'true' else 'off'
                self.stdout.write(f'Quality Hub library {client.library_id}. Key configured. Upload flag {state}.')
                if options['collections']:
                    ids = client.collections()
                    for route, label in COLLECTIONS.items():
                        self.stdout.write(f'{label}  {ids[route]}')
                else:
                    self.stdout.write('Local check only. Use --collections for read-only verification.')
            finally:
                client.close()
        except StreamError as exc:
            raise CommandError(str(exc)) from None
        except (DatabaseError, psycopg.Error):
            raise CommandError('Cannot verify the Quality Hub schema.') from None
