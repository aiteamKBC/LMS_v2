"""Index authored curriculum only. No learner tables, meetings or AI calls."""
from django.core.management.base import BaseCommand, CommandError

from qms_api.hub_library import Library, build_library
from qms_api.hub_files import preflight


class Command(BaseCommand):
    help = 'Check the Quality Hub reference library. Use --apply to persist new curriculum versions.'

    def add_arguments(self, parser):
        scope = parser.add_mutually_exclusive_group(required=True)
        scope.add_argument('--programme')
        scope.add_argument('--all-programmes', action='store_true')
        parser.add_argument('--module')
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--read-files', action='store_true', help='Check and extract LMS curriculum uploads.')

    def handle(self, *args, **options):
        programme, module = options['programme'], options['module']
        if not options['all_programmes'] and not (programme or '').strip():
            raise CommandError('Specify a programme.')
        if module is not None and (not programme or not module.strip()):
            raise CommandError('Specify a programme and module together.')
        if options['read_files']:
            preflight()
        library = Library(write=options['apply'], read_files=options['read_files'])
        counts = build_library(library, programme, module)
        if not counts['modules']:
            raise CommandError('No active curriculum components in this scope.')
        self.stdout.write(' '.join(f'{name}={value}' for name, value in counts.items()))
        if counts.get('unavailable'):
            raise CommandError('Some curriculum documents could not be verified. No missing content was indexed.')
