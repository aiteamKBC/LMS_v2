"""Reconcile imported Progress Reviews held by the former summary requirement."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from coach_api.migrated_completion import complete, validate_completion
from coach_api.migrated_completion_views import _mirror_status
from coach_api.models import ImportedReviewInstance
from coach_api.progress_review_completion import saved_state, summary_field, summary_saved
from coach_api.review_sources import ReviewIdentityConflict
from coach_api.reviews.application.definitions import _imported_review_definition
from coach_api.calendar_booking.application.reservations import _owned_migrated_overlay


def awaiting_legacy_summary(overlay):
    return bool(overlay and overlay.status == 'awaiting-signature' and not overlay.completed_at
                and overlay.signature_requirements and saved_state(overlay).get('version') == 1
                and summary_field(overlay) and not summary_saved(overlay))


class Command(BaseCommand):
    help = 'Preview or complete fully signed imported Progress Reviews that were waiting for a Meeting Summary.'

    def add_arguments(self, parser):
        parser.add_argument('--event-key', action='append', help='Optionally restrict to specific imported review keys.')
        parser.add_argument('--apply', action='store_true', help='Complete eligible reviews. Defaults to read-only.')
        parser.add_argument('--expected-database', help='Verified database name for an apply run.')
        parser.add_argument('--expected-branch', help='Verified Neon branch ID, when present.')

    def handle(self, *args, **options):
        apply = options['apply']
        if apply:
            self.verify_target(options)
        candidates = ImportedReviewInstance.objects.filter(
            status='awaiting-signature', completed_at__isnull=True, source_review_id__isnull=False,
            meeting_intelligence__progressReviewCompletion__version=1,
        )
        if options['event_key']:
            candidates = candidates.filter(event_key__in=options['event_key'])
        eligible, skipped = 0, 0
        for candidate in candidates.order_by('pk').iterator(chunk_size=100):
            try:
                if self.process(candidate, apply=apply):
                    eligible += 1
                else:
                    skipped += 1
            except (ValueError, ReviewIdentityConflict):
                skipped += 1
        action = 'Completed' if apply else 'Eligible'
        self.stdout.write(f'{action}: {eligible}. Skipped after validating scope or signatures: {skipped}.')

    def process(self, candidate, *, apply):
        if not awaiting_legacy_summary(candidate):
            return False
        owner = candidate.owner_email
        definition = _imported_review_definition(owner, candidate.event_key, pdf_only=True)
        if not definition or not definition['migratedForm']:
            return False
        if not apply:
            validate_completion(candidate)
            return True
        with transaction.atomic():
            overlay = _owned_migrated_overlay(owner, definition, lock=True, lock_calendar=True)
            if not overlay or overlay.pk != candidate.pk or not awaiting_legacy_summary(overlay):
                return False
            complete(overlay)
            _mirror_status(overlay)
        return True

    def verify_target(self, options):
        database, branch = str(connection.settings_dict['NAME']), None
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database(), current_setting('neon.branch_id', true)")
                database, branch = cursor.fetchone()
        if database != options['expected_database'] or (branch or None) != options['expected_branch']:
            raise CommandError('The connected database or branch does not match the verified apply target.')
