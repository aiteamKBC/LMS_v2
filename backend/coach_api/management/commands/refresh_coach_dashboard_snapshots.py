from django.core.management.base import BaseCommand, CommandError

class Command(BaseCommand):
    help = "Retired: Coach Dashboard snapshots were replaced by the shared read-model repository."

    def add_arguments(self, parser):
        parser.add_argument("--coach", dest="coach_email")
        parser.add_argument(
            "--due", action="store_true",
            help="Only rebuild coaches whose snapshot is older than the hourly interval, "
                 "claiming each one exactly as the background schedule does.",
        )

    def handle(self, *args, **options):
        raise CommandError(
            "This command is retired. Coach Dashboard projections use the shared "
            "platform_read_models repository and application refresh queue."
        )
