"""Report the retired legacy programme-plan backfill candidates.

The report is retained so operators can identify the historical cohort that the
old command targeted. It performs no mutation. Reconstructing normalized
ownership from a missing or stale compatibility payload would silently override
explicit empty plans and is therefore prohibited.

    python manage.py assign_programme_plans
``--apply`` is intentionally rejected. Canonical ownership must be changed by
the versioned Training Plan writers, never reconstructed from this legacy JSON
backfill.
"""
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from learner_api.learning_plan import _programme_modules
from learner_api.mappers import _s, stored_training_plan
from learner_api.models import EnrolmentUser


class Command(BaseCommand):
    help = "Report retired programme-plan backfill candidates; writes are disabled."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true",
                            help="Retired: always fails without writing.")
        parser.add_argument("--programme", default=None,
                            help="Restrict to one programme name.")

    def handle(self, *args, **options):
        apply_changes = bool(options.get("apply"))
        only = _s(options.get("programme"))
        if apply_changes:
            raise CommandError(
                "This legacy JSON-to-normalized backfill is retired. "
                "Use the canonical versioned Training Plan writers."
            )

        sources = list(EnrolmentUser.all_learners.all())
        if only:
            sources = [s for s in sources if _s(getattr(s, "programme", "")) == only]

        # Resolved once per programme: the module lookup is the expensive part
        # and every learner on a programme gets the same answer.
        catalogue = {}
        planned, already, no_modules = [], [], Counter()
        for source in sources:
            programme = _s(getattr(source, "programme", ""))
            if stored_training_plan(source):
                already.append(source)
                continue
            if programme not in catalogue:
                catalogue[programme] = _programme_modules(programme)
            modules = catalogue[programme]
            if not modules:
                no_modules[programme or "(none)"] += 1
                continue
            planned.append((source, modules))

        self.stdout.write(f"Learners considered            : {len(sources)}")
        self.stdout.write(f"  already have a plan (skipped): {len(already)}")
        self.stdout.write(f"  will be given a plan         : {len(planned)}")
        if no_modules:
            self.stdout.write(self.style.WARNING(
                "  no live modules for their programme, so left without a plan:"
            ))
            for programme, count in no_modules.most_common():
                self.stdout.write(f"    {programme:<44} {count}")

        by_programme = Counter(_s(getattr(s, "programme", "")) for s, _m in planned)
        for programme, count in by_programme.most_common():
            modules = catalogue[programme]
            self.stdout.write(
                f"    {programme:<44} {count:>4} learner(s) x {len(modules)} module(s)"
            )

        self.stdout.write(self.style.WARNING(
            "\nDry run only -- the legacy backfill writer is permanently disabled."
        ))
