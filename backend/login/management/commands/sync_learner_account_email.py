"""Synchronize an existing learner login account from canonical ownership.

Dry-run is the default.  The command deliberately cannot create an account or
repair an identity bridge: it is only for an existing account whose enrolment
row and canonical profile already agree on the email address.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from learner_api.models import LearnerProfile
from login.identity import AccountError, describe_subject, ensure_account, fetch_subject
from login.models import LoginAccount, SUBJECT_LEARNER
from login.security import normalize_email


class Command(BaseCommand):
    help = "Dry-run or synchronize selected learner login-account emails."

    def add_arguments(self, parser):
        parser.add_argument(
            "--account-id", action="append", type=int, required=True,
            help="Existing auth.Login_accounts id. Repeat for each account.",
        )
        parser.add_argument(
            "--apply", action="store_true",
            help="Apply the validated synchronization. Without it, report only.",
        )

    def handle(self, *args, **options):
        account_ids = list(dict.fromkeys(options["account_id"]))
        apply_changes = bool(options["apply"])

        with transaction.atomic(using="enrolment"):
            accounts = list(
                LoginAccount.objects.using("enrolment").select_for_update()
                .filter(pk__in=account_ids).order_by("pk")
            )
            found = {account.pk for account in accounts}
            missing = [account_id for account_id in account_ids if account_id not in found]
            if missing:
                raise CommandError(f"Login account(s) not found: {', '.join(map(str, missing))}")

            prepared = []
            for account in accounts:
                if account.subject_type != SUBJECT_LEARNER:
                    raise CommandError(f"Account {account.pk} is not learner-owned.")
                subject = fetch_subject(account.subject_type, account.subject_id)
                if subject is None:
                    raise CommandError(f"Account {account.pk} has no valid enrolment owner.")
                profiles = list(
                    LearnerProfile.objects.using("enrolment")
                    .filter(enrolment_id=account.subject_id)
                    .only("id", "enrolment_id", "email")[:2]
                )
                if len(profiles) != 1:
                    raise CommandError(
                        f"Account {account.pk} requires exactly one canonical learner profile."
                    )
                expected = normalize_email(subject.email)
                if not expected or normalize_email(profiles[0].email) != expected:
                    raise CommandError(
                        f"Account {account.pk} enrolment/profile emails do not agree."
                    )
                _email, expected_name, expected_role = describe_subject(SUBJECT_LEARNER, subject)
                if account.display_name != expected_name or account.role != expected_role:
                    raise CommandError(
                        f"Account {account.pk} has non-email identity drift requiring separate review."
                    )
                prepared.append((account, subject, expected))

            for account, subject, expected in prepared:
                action = "unchanged" if normalize_email(account.email) == expected else "update"
                self.stdout.write(f"account {account.pk}: {action}")
                if apply_changes and action == "update":
                    try:
                        synced, created = ensure_account(
                            SUBJECT_LEARNER, subject.pk, subject=subject, activate=False,
                        )
                    except AccountError as exc:
                        raise CommandError(f"Account {account.pk} could not be synchronized: {exc}") from None
                    if created or synced.pk != account.pk or normalize_email(synced.email) != expected:
                        raise CommandError(f"Account {account.pk} synchronization postcondition failed.")

            if not apply_changes:
                transaction.set_rollback(True, using="enrolment")
                self.stdout.write(self.style.WARNING("Dry run -- no changes written."))
            else:
                self.stdout.write(self.style.SUCCESS(f"Synchronized {len(prepared)} account(s)."))
