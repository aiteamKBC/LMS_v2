from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ObjectDoesNotExist

from coach_api.review_followup import transfer_followup


class Command(BaseCommand):
    help = 'Preview or explicitly transfer one past imported MCM follow-up, preserving its meeting.'

    def add_arguments(self, parser):
        for name in ('learner-id', 'source-review-id', 'calendar-id'):
            parser.add_argument('--' + name, type=int, required=True)
        for name in ('coach-id', 'actor', 'reason'):
            parser.add_argument('--' + name, required=True)
        parser.add_argument('--apply', action='store_true', help='Apply the verified transfer; default is preview.')

    def handle(self, *args, **options):
        try:
            result = transfer_followup(**{key: options[key] for key in (
                'learner_id', 'source_review_id', 'calendar_id', 'coach_id', 'actor', 'reason', 'apply')})
        except (ValueError, ObjectDoesNotExist) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'Review follow-up: {result}. Original meeting preserved.')
