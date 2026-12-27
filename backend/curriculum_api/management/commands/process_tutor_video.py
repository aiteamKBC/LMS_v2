"""Run one leased tutors-only video job in an ephemeral ECS task."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Prepare one queued tutor recording; never accepts arbitrary URLs or file paths.'

    def add_arguments(self, parser):
        parser.add_argument('--job-id', required=True)

    def handle(self, *args, **options):
        from curriculum_api.tutor_video_jobs import run_job
        run_job(options['job_id'])
        self.stdout.write('Tutor video task finished its saved job.')
