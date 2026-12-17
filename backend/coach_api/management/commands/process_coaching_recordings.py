from django.core.management.base import BaseCommand, CommandError
from coach_api.recordings_jobs import run_one


class Command(BaseCommand):
    help = 'Process durable coach calendar/evidence jobs; recordings stay in SharePoint.'

    def add_arguments(self, parser):
        parser.add_argument('--coach-email', default='')
        parser.add_argument('--kind', choices=('metadata', 'archive', 'all', 'review-links'), default='metadata')
        parser.add_argument('--limit', type=int, default=100)

    def handle(self, **options):
        if options['limit'] < 1:
            raise CommandError('Choose a positive job limit.')
        if options['kind'] == 'archive':
            raise CommandError('Coach calendar recordings use SharePoint only; Azure copying is disabled.')
        kinds = ('review-link',) if options['kind'] == 'review-links' else ('calendar', 'evidence', 'attendance', 'review-evidence')
        if options['kind'] == 'review-links':
            from coach_api.outlook_review_links import register_lms_review_bookings
            register_lms_review_bookings(owner=options['coach_email'].strip())
        count = failures = 0
        while count < options['limit']:
            claim = {'owner': options['coach_email'].strip().casefold() or None}
            if count % 5 == 4:
                claim['prefer_overdue'] = True
            status = run_one(kinds, **claim)
            if status is None:
                break
            count += 1
            failures += status == 'failed'
        self.stdout.write(f'Processed {count} job(s); failed={failures}. Inspect calendar/evidence status for acceptance.')
        if failures:
            raise CommandError('Some coaching recording jobs failed. Previous evidence and retry state were retained.')
