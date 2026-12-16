"""Explicit worker for feedback emails. Nothing runs during web startup."""
import json
import os
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connection
from django.utils import timezone

from engagement_api.assignment_notice_discovery import discover_imported_reviews, discover_linked_employers
from engagement_api.assignment_notice_worker import configured_origin, dispatch_notices
from engagement_api.assignment_notices import activation_time
from engagement_api.module_feedback import sync_module_feedback


class Command(BaseCommand):
    help = 'Discover and send new feedback assignment emails only after explicit activation.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--send', action='store_true', help='Permit real email delivery for this invocation.')
        parser.add_argument('--watch', action='store_true', help='Continue processing bounded batches.')
        parser.add_argument('--interval', type=int, default=60)
        parser.add_argument('--module-interval', type=int, default=900)
        parser.add_argument('--limit', type=int, default=25)

    def handle(self, *args, **options):
        start = activation_time()
        if not options['send'] or start is None:
            raise CommandError('Assignment email delivery is disabled. Explicit --send and a valid activation are required.')
        if start > timezone.now():
            raise CommandError('Assignment email activation time has not arrived.')
        if connection.vendor != 'postgresql':
            raise CommandError('The assignment worker requires the canonical PostgreSQL database.')
        try:
            origin = configured_origin(os.environ.get('FRONTEND_URL'))
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        limit = options['limit']
        if not 1 <= limit <= 100 or options['interval'] < 15 or options['module_interval'] < 300:
            raise CommandError('Use a limit of 1–100, an interval of at least 15s and a module interval of at least 300s.')
        review_after = employer_after = 0
        next_module_sync = 0
        try:
            while True:
                if activation_time() != start:
                    raise CommandError('Assignment email activation changed. Restart the worker with the approved settings.')
                close_old_connections()
                report = {}
                if time.monotonic() >= next_module_sync:
                    next_module_sync = time.monotonic() + options['module_interval']
                    try:
                        sync_module_feedback()
                    except Exception:
                        report['modules'] = {'failed': 1}
                try:
                    review_after, report['reviews'] = discover_imported_reviews(start=start, after_id=review_after, limit=limit)
                except Exception:
                    report['reviews'] = {'failed': 1}
                try:
                    employer_after, report['employers'] = discover_linked_employers(start=start, after_id=employer_after, limit=limit)
                except Exception:
                    report['employers'] = {'failed': 1}
                try:
                    report['mail'] = dispatch_notices(origin=origin, limit=limit)
                except Exception:
                    report['mail'] = {'failed': 1}
                self.stdout.write(json.dumps(report, sort_keys=True))
                if not options['watch']:
                    if any(counts.get('failed') or counts.get('mail_not_configured') or counts.get('uncertain')
                           for counts in report.values()):
                        raise CommandError('Some assignment notification work failed or has an unknown outcome.')
                    return
                time.sleep(options['interval'])
        except KeyboardInterrupt:
            return
