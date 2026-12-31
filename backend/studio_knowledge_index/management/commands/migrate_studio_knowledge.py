"""Forward-only Development entry point for the owner-approved derived schema."""
import json
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from studio_knowledge_index.executor import execute


class Command(BaseCommand):
    help = 'Apply exactly Studio knowledge 0001 on approved Development, without unrelated post_migrate provisioning.'

    def add_arguments(self, parser):
        parser.add_argument('--execute-development', action='store_true', required=True)
        parser.add_argument('--plan', action='store_true')

    def handle(self, *args, **options):
        try:
            result = execute(connections['default'], development=True, plan_only=options['plan'])
        except RuntimeError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
