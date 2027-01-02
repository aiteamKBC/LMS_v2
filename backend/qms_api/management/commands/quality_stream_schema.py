"""Explicit isolated migration. Bare invocation is read-only."""
import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from qms_api.quality_stream.schema import SafetyError, run


class Command(BaseCommand):
    requires_system_checks = []
    help = 'Plan or run the isolated quality_hub video migration.'

    def add_arguments(self, parser):
        parser.add_argument('action', choices=['plan','rehearse','apply','revert'], nargs='?', default='plan')
        parser.add_argument('--target', default='')
        parser.add_argument('--production-release', action='store_true')

    def handle(self, action, target, production_release, **options):
        try:
            return run(action, target, production_release)
        except SafetyError as exc:
            raise CommandError(str(exc)) from None
        except (DatabaseError, psycopg.Error):
            raise CommandError('Schema check or transaction failed. Check permissions and catalogue.') from None
