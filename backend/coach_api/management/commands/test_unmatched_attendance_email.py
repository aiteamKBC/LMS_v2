"""Explicit single-recipient test; historical notices never enter the auto queue."""
import os

from django.core.management.base import BaseCommand, CommandError
from learner_api.weekly_read_cache import weekly_read_scope
from login import email_azure
from coach_api.unmatched_notifications import coach_owners
from coach_api.unmatched_attendance import coach_modules, saved_session, review_payload
from coach_api.unmatched_notifications import message


class Command(BaseCommand):
    help = 'Preview one coach/session notification. --send explicitly sends one test email without changing attendance or the rollout boundary.'

    def add_arguments(self, parser):
        parser.add_argument('--coach-email', required=True)
        parser.add_argument('--series-id', required=True)
        parser.add_argument('--session-number', type=int, required=True)
        parser.add_argument('--module-id', required=True)
        parser.add_argument('--origin', default=None)
        parser.add_argument('--send', action='store_true')

    def handle(self, *args, **options):
        owner = options['coach_email'].strip().casefold()
        with weekly_read_scope():
            if owner not in coach_owners():
                raise CommandError('The recipient must be an existing coach account.')
            allowed = coach_modules(owner).get(options['module_id'], set())
            if not allowed:
                raise CommandError('The coach has no assigned learners in this module.')
            session = saved_session(options['series_id'], options['session_number'], options['module_id'])
            payload = review_payload(session, options['module_id'], allowed) if session else None
            if not payload or not payload['reportReady'] or not payload['participants']:
                raise CommandError('No completed unmatched attendance report is available for this coach and session.')
        body = message(payload, options['origin'] or os.environ.get('FRONTEND_URL', ''), preview=True)
        self.stdout.write(f'Test preview: {len(payload["participants"])} unmatched participant(s); {len(payload["candidates"])} permitted learner choice(s).')
        if not options['send']:
            self.stdout.write('No email sent. Add --send only for an authorized single-recipient test.')
            return
        if not email_azure.is_configured():
            raise CommandError('Email delivery is not configured.')
        try:
            accepted, _ = email_azure.send_mail(to=owner, **body, sender_name='KBC Learning Support',
                                               save_to_sent=True, redact_logs=True)
        except Exception:
            raise CommandError('Delivery status is uncertain. Check the mailbox before attempting another send.') from None
        if not accepted:
            raise CommandError('Delivery was not confirmed. Check the mailbox before attempting another send.')
        self.stdout.write('Test email accepted by the mail provider. No attendance or automatic notification records changed.')
