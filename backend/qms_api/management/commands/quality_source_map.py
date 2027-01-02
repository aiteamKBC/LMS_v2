"""Operator-only migration for one external reference table."""
from django.core.management.base import BaseCommand,CommandError
from django.db import DatabaseError
import psycopg

from qms_api.quality_stream import source_schema
from qms_api.quality_stream.client import StreamError
from qms_api.quality_stream.schema import SafetyError
from django.db import connections


class Command(BaseCommand):
    requires_system_checks=[]
    help='Read-only plan by default. Explicitly targeted migration in quality_hub only.'

    def add_arguments(self,parser):
        parser.add_argument('action',choices=['plan','rehearse','apply'],nargs='?',default='plan')
        parser.add_argument('--target')
        parser.add_argument('--confirm')

    def handle(self,action,target,confirm,**options):
        try:
            db=connections['default']
            if db.vendor!='postgresql' or not db.get_autocommit() or db.in_atomic_block:
                raise CommandError('Use a standalone PostgreSQL connection.')
            db.ensure_connection()
            return source_schema.run(db.connection,action,target,confirm)
        except (StreamError,SafetyError) as exc:
            raise CommandError(str(exc)) from None
        except (DatabaseError,psycopg.Error):
            raise CommandError('Mapping schema unavailable. Inspect plan before retrying.') from None
