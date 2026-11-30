from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.utils import timezone

from coach_api.activity_plan_snapshots import ALIAS, ensure_profiles, refresh_one, store
from learner_api.models import LearnerProfile


class Command(BaseCommand):
    help = 'Refresh at most 100 explicitly selected learner Activities summaries once.'

    def add_arguments(self, parser):
        parser.add_argument('--learner-ids', type=int, nargs='+', required=True,
                            help='Current learners.id values; no global discovery or retries.')

    def handle(self, *args, **options):
        ids = sorted(set(options['learner_ids']))
        if not ids or len(ids) > 100 or any(pk <= 0 or pk >= 2**63 for pk in ids):
            raise CommandError('Supply between 1 and 100 positive learner IDs.')
        try:
            found = set(LearnerProfile.objects.using(ALIAS).filter(
                pk__in=ids, enrolment_id__isnull=False).values_list('pk', flat=True))
            if found != set(ids):
                raise CommandError('Every selected learner must exist and have a linked account.')
            ensure_profiles(ids)
            store().filter(scope_id__in=list(map(str, ids))).update(expires_at=timezone.now())
            with ThreadPoolExecutor(max_workers=4) as pool:
                jobs = [pool.submit(refresh_one, [pk]) for pk in ids]
                results = [job.result() for job in jobs]
            self.stdout.write(f'Refreshed: {sum(results)}; not refreshed: {len(ids) - sum(results)}')
            if not all(results):
                raise CommandError('Some selected summaries failed, changed, or were busy. No automatic retry was started.')
        finally:
            connections.close_all()
