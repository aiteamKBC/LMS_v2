"""Explicit worker for feedback emails. Nothing runs during web startup."""
import json
import os
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, close_old_connections, connection
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from engagement_api.assignment_notice_discovery import discover_imported_reviews, discover_linked_employers
from engagement_api.assignment_notice_worker import configured_origin, dispatch_notices
from engagement_api.assignment_notices import activation_time
from engagement_api.employer_review_emails import dispatch_batch as dispatch_employer_reviews
from engagement_api.module_feedback import sync_module_feedback


IDLE_POLL_SECONDS = 15 * 60
WAITING_OUTCOMES = {'awaiting_identity', 'awaiting_eligibility', 'pending', 'eligible_managers', 'unavailable'}


def employer_activation_time():
    try:
        start = parse_datetime(os.environ.get('EMPLOYER_REVIEW_EMAILS_START_AT', ''))
    except ValueError:
        start = None
    if not start or timezone.is_naive(start) or start > timezone.now():
        raise CommandError('Set EMPLOYER_REVIEW_EMAILS_START_AT to a past ISO 8601 instant with a timezone.')
    if activation_time() is not None:
        raise CommandError('Disable general assignment emails before using --employers-only.')
    return start


class Command(BaseCommand):
    help = 'Discover and send new feedback assignment emails only after explicit activation.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--employers-only', action='store_true',
                            help='Process only invited line managers with completed Progress Reviews. Preview without --send.')
        parser.add_argument('--send', action='store_true', help='Permit real email delivery for this invocation.')
        parser.add_argument('--watch', action='store_true', help='Continue processing bounded batches.')
        parser.add_argument('--interval', type=int, default=60)
        parser.add_argument('--module-interval', type=int, default=900)
        parser.add_argument('--limit', type=int, default=25)

    def handle(self, *args, **options):
        employers_only = options['employers_only']
        get_start = employer_activation_time if employers_only else activation_time
        start = get_start()
        if not employers_only and (not options['send'] or start is None):
            raise CommandError('Assignment email delivery is disabled. Explicit --send and a valid activation are required.')
        if options['watch'] and not options['send']:
            raise CommandError('Continuous mode requires explicit --send.')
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
        interval = options['interval']
        poll_delay = interval
        max_poll_delay = max(interval, IDLE_POLL_SECONDS)
        try:
            while True:
                if get_start() != start:
                    raise CommandError('Assignment email activation changed. Restart the worker with the approved settings.')
                close_old_connections()
                report = {}
                if employers_only:
                    # Do not reconcile learner assignments, consume their Review
                    # outbox, or dispatch anything from the general queue.
                    try:
                        employer_after, counts = dispatch_employer_reviews(
                            start=start, origin=origin, limit=limit, after=employer_after, send=options['send'],
                        )
                    except ValueError as exc:
                        raise CommandError(str(exc)) from None
                    except DatabaseError:
                        counts = {'failed': 1}
                    report['employers' if options['send'] else 'preview'] = counts
                else:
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
                           or (employers_only and counts.get('retry'))
                           for counts in report.values()):
                        raise CommandError('Some assignment notification work failed or has an unknown outcome.')
                    return
                made_progress = any(
                    count for counts in report.values() for outcome, count in counts.items()
                    if outcome not in WAITING_OUTCOMES
                )
                if review_after or employer_after or made_progress:
                    poll_delay = interval
                else:
                    poll_delay = min(max_poll_delay, poll_delay * 2)
                wait = poll_delay
                if not employers_only:
                    wait = min(wait, max(interval, next_module_sync - time.monotonic()))
                time.sleep(wait)
        except KeyboardInterrupt:
            return
