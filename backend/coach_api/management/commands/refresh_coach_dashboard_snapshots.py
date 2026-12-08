from django.core.management.base import BaseCommand, CommandError

from coach_api.dashboard_snapshot_scheduler import coach_emails, refresh_due_snapshots


class Command(BaseCommand):
    help = (
        "Manually refresh one explicitly selected Coach Dashboard summary. "
        "There is no automatic schedule or all-coach discovery."
    )

    def add_arguments(self, parser):
        parser.add_argument("--coach", dest="coach_email", required=True)
        parser.add_argument(
            "--due", action="store_true",
            help="Only rebuild the selected coach if the snapshot is due, using "
                 "the existing age/version claim to avoid overlapping manual rebuilds.",
        )

    def handle(self, *args, **options):
        requested = (options.get("coach_email") or "").strip().lower()
        if not requested:
            raise CommandError("Provide --coach with an explicit Coach email.")
        emails = coach_emails(requested)
        if not emails:
            raise CommandError("No Coach account matches that email.")
        counts = refresh_due_snapshots(emails=emails, force=not options.get("due"))
        self.stdout.write(
            f"Done. refreshed={counts['refreshed']} skipped={counts['skipped']} failed={counts['failed']}"
        )
        if counts["failed"]:
            raise CommandError(
                "Could not refresh the Coach Dashboard snapshot for: " + ", ".join(counts["failedCoaches"])
            )
