"""Run explicitly after migration/target verification; no process starts on import."""
import json
import time
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from engagement_api.quality_ticket_automation import retry_pending, reconcile_closures
from learner_api.support_tickets import TicketError


class Command(BaseCommand):
    help = 'Retry queued future Feedback tickets and synchronize Ticketing-system closures back into the LMS.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--watch', action='store_true', help='Continue processing every --interval seconds.')
        parser.add_argument('--interval', type=int, default=30)
        parser.add_argument('--limit', type=int, default=100)
        parser.add_argument('--after-id', default='', help='Resume the closure scan at a previously returned cursor.')

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 1000 or options['interval'] < 10:
            raise CommandError('Use a limit of 1–1000 and an interval of at least 10 seconds.')
        cursor = options['after_id']
        if cursor:
            try:
                cursor = str(UUID(cursor))
            except ValueError:
                raise CommandError('Use a valid ticket UUID cursor.') from None
        try:
            while True:
                result = {'creation': retry_pending(limit=options['limit']),
                          'closures': reconcile_closures(limit=options['limit'], after_id=cursor)}
                self.stdout.write(json.dumps(result, sort_keys=True))
                cursor = result['closures']['nextCursor']
                if not options['watch']:
                    if result['creation']['failed'] or result['closures']['unavailable']:
                        raise CommandError('Some ticket synchronizations are still pending; inspect the counts above.')
                    return
                time.sleep(options['interval'])
        except (DatabaseError, TicketError):
            raise CommandError('Quality ticket reconciliation is unavailable. No successful synchronization is assumed.') from None
        except KeyboardInterrupt:
            return
