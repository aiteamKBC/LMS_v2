"""Opt in only after the ticket portal supports learner-free incidents."""
from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_datetime

from curriculum_api.montage_incidents import configure


class Command(BaseCommand):
    help = 'Configure automated video alerts. The suggested staff member is not an exclusive resolver.'

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument('--staff-login-id', type=int)
        group.add_argument('--disable', action='store_true')
        parser.add_argument('--since', help='Inclusive UTC cutoff for existing jobs, ISO 8601 with offset.')

    def handle(self, *args, **options):
        try:
            if options['disable']:
                configure()
            else:
                configure(options['staff_login_id'], since=parse_datetime(options.get('since') or ''))
        except Exception as exc:
            raise CommandError(f'Alert configuration failed ({type(exc).__name__}). Verify the staff mapping and cutoff.') from None
        self.stdout.write('Montage alerts disabled.' if options['disable'] else 'Ai Team routing configured.')
