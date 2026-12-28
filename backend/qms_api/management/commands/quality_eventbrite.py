"""Explicit manual import. No worker, Teams sync or AI invocation."""
import requests
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from qms_api.hub_eventbrite import EventbriteReader, ImportFailure, collect, persist


class Command(BaseCommand):
    help = 'Preview Eventbrite counts. Add --apply to save a complete Quality Hub snapshot.'

    def add_arguments(self, parser):
        parser.add_argument('--scope', required=True, choices=('online', 'in-person', 'all'))
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        try:
            with requests.Session() as client:
                snapshots = collect(EventbriteReader(client), options['scope'])
            if options['apply']:
                persist(snapshots)
        except ImportFailure as exc:
            raise CommandError(str(exc)) from None
        except DatabaseError:
            raise CommandError('Eventbrite snapshot write failed. Check the database and migrations.') from None
        tickets = [t for s in snapshots for t in s.tickets]
        counts = {
            'events': len(snapshots), 'tickets': len(tickets),
            'checked_in': sum(t.checked_in is True for t in tickets),
            'unknown_check_in': sum(t.checked_in is None for t in tickets),
            'cancelled': sum(t.cancelled is True for t in tickets),
            'refunded': sum(t.refunded is True for t in tickets),
        }
        label = 'Saved' if options['apply'] else 'Preview'
        self.stdout.write(label + ' ' + ' '.join(f'{k}={v}' for k, v in counts.items()))
