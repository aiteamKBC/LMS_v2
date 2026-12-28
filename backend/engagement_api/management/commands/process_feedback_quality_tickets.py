"""Run explicitly after migration/target verification; no process starts on import."""
import json
import logging
import time
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from engagement_api.quality_ticket_automation import reconcile_all, retry_pending
from engagement_api.lecture_attribution import process_pending

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Retry queued future Feedback tickets and synchronize Ticketing-system closures back into the LMS.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--watch', action='store_true', help='Continue processing every --interval seconds.')
        parser.add_argument('--interval', type=int, default=30)
        parser.add_argument('--limit', type=int, default=100, help='Page size; every page is processed on each pass.')
        parser.add_argument('--after-id', default='', help='Start the first closure scan after this ticket UUID.')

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
                try:
                    lecturers = process_pending(limit=min(options['limit'], 25))
                except Exception as exc:
                    # A late transcript or an unavailable identity source must
                    # never hold up unrelated feedback tickets.
                    logger.warning('Lecture attribution unavailable (%s)', type(exc).__name__)
                    lecturers = {'failed': 1}
                try:
                    result = {'creation': retry_pending(limit=options['limit']),
                              'lecturers': lecturers,
                              'closures': reconcile_all(limit=options['limit'], after_id=cursor)}
                except Exception:  # noqa: BLE001 - in watch mode the worker keeps running.
                    if not options['watch']:
                        raise CommandError('Quality ticket reconciliation is unavailable. '
                                           'No successful synchronization is assumed.') from None
                    logger.exception('Quality ticket pass failed; retrying after the interval.')
                    result = None
                cursor = ''
                if result is not None:
                    self.stdout.write(json.dumps(result, sort_keys=True))
                if not options['watch']:
                    if lecturers.get('failed'):
                        raise CommandError('Some feedback lecturers could not be matched. Check the review queue.')
                    if (result['creation']['failed'] or result['closures']['unavailable']
                            or result['closures']['skipped']):
                        raise CommandError('Some ticket synchronizations are still pending; inspect the counts above.')
                    return
                time.sleep(options['interval'])
        except KeyboardInterrupt:
            return
