"""Retry future Quality review tickets after the v5 schema is installed."""
import json

from django.core.management.base import BaseCommand, CommandError

from coach_api.quality_review_store import ReviewUnavailable
from coach_api.quality_review_tickets import retry_pending
from learner_api.support_tickets import TicketError


class Command(BaseCommand):
    help = 'Retry queued Quality review tickets in the configured Coaching Session database.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=100)

    def handle(self, *args, **options):
        try:
            result = retry_pending(limit=options['limit'])
        except (ReviewUnavailable, TicketError, ValueError):
            raise CommandError('Quality review ticket synchronization is unavailable. Verify the database target and retry.') from None
        self.stdout.write(json.dumps(result, sort_keys=True))
        if result['failed']:
            raise CommandError('Some Quality review tickets remain pending; inspect the counts above.')
