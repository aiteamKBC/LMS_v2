from django.core.management.base import BaseCommand, CommandError
from qms_api.hub_pilot import assignment_review, pilot, reassess_satisfaction
from qms_api.hub_files import preflight


class Command(BaseCommand):
    help = 'Verify one completed LMS session. Sending is explicit and limited to one request per pilot slot.'

    def add_arguments(self, parser):
        parser.add_argument('kind', choices=['PR', 'MCM'])
        parser.add_argument('--send', action='store_true')
        parser.add_argument('--retry-unavailable', action='store_true')
        parser.add_argument('--retry-invalid-mcm', action='store_true')
        parser.add_argument('--satisfaction-only', action='store_true')
        parser.add_argument('--assignment-session', help='One MCM session ID. --send requires an unassessed session.')
        sources = parser.add_mutually_exclusive_group()
        sources.add_argument('--read-files', action='store_true', help='Read linked files during a single assignment dry run.')
        sources.add_argument('--text-only', action='store_true', help='Use linked LMS text only and record excluded files.')

    def handle(self, *args, **options):
        try:
            if options['assignment_session'] is not None:
                if (options['kind'] != 'MCM' or options['retry_unavailable']
                        or options['retry_invalid_mcm'] or options['satisfaction_only']):
                    raise CommandError('Assignment review requires one MCM without retry or satisfaction flags.')
                if options['read_files'] or (options['send'] and not options['text_only']):
                    preflight(learner=True)
                outcome = assignment_review(options['assignment_session'], send=options['send'],
                                            read_files=options['read_files'], text_only=options['text_only'])
            elif options['read_files'] or options['text_only']:
                raise CommandError('Specify --assignment-session')
            elif options['satisfaction_only']:
                if options['kind'] != 'MCM' or options['retry_unavailable'] or options['retry_invalid_mcm']:
                    raise ValueError('Only the existing MCM pilot can be revised')
                outcome = reassess_satisfaction(options['send'])
            else:
                if options['kind'] == 'MCM' and options['send']:
                    preflight(learner=True)
                outcome = pilot(options['kind'], options['send'], options['retry_unavailable'], options['retry_invalid_mcm'])
        except CommandError:
            raise
        except Exception as exc:
            raise CommandError(type(exc).__name__) from None
        if outcome.startswith(('failed','no verified')):
            raise CommandError(outcome)
        self.stdout.write(outcome)
