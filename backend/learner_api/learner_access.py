"""Suspend or restore a learner login without editing the enrolment."""
import json

from django.db import DatabaseError, transaction
from django.db.models.functions import Lower, Trim
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from login.models import LoginAccount, LoginAudit, ROLE_LEARNER, SUBJECT_LEARNER
from login.permissions import require_access
from login.security import client_ip, normalize_email, user_agent
from login.sessions import revoke_all_for_account

from .account_identity import email_owner
from .constants import ACCESS_ENROLMENT
from .models import EnrolmentUser


REASONS = {
    "payment": "Payment outstanding",
    "administrative": "Administrative hold",
    "other": "Other",
}


def _error(message, status=400):
    return JsonResponse({"error": message}, status=status)


@csrf_exempt
@require_POST
@require_access(ACCESS_ENROLMENT)
def change_learner_access(request, pk):
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        return _error("Missing X-Requested-With header.", 403)
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return _error("Invalid JSON body.")
    if not isinstance(data, dict) or data.get("action") not in ("suspend", "restore"):
        return _error("Choose suspend or restore.")
    action = data["action"]
    reason = data.get("reason")
    if action == "suspend" and (not isinstance(reason, str) or reason not in REASONS):
        return _error("Select a reason for suspending access.")

    try:
        with transaction.atomic(using="enrolment"):
            # Use the same lock order as identity corrections and archive changes.
            learner = EnrolmentUser.all_learners.select_for_update().only(
                "id", "email", "status",
            ).get(pk=pk)
            if (learner.status or "").strip().casefold() == "archived":
                return _error("This learner is archived. Refresh the directory.", 409)
            account = LoginAccount.objects.select_for_update().get(
                subject_id=learner.pk, subject_type=SUBJECT_LEARNER, role=ROLE_LEARNER,
            )
            email = normalize_email(learner.email)
            if (not email or normalize_email(account.email) != email
                    or email_owner(email, exclude_id=pk) is not None
                    or LoginAccount.objects.annotate(address=Lower(Trim("email")))
                    .filter(address=email).exclude(pk=account.pk).exists()):
                return _error("Ask an administrator to check this learner’s linked accounts.", 409)

            active = action == "restore"
            if account.is_active == active:
                return _error("Access has already changed. Refresh the directory.", 409)
            # Never clear a password lockout or change a programme status here.
            account.is_active = active
            account.save(update_fields=["is_active", "updated_at"])
            # Older admin suspensions may have left sessions behind. Restoring
            # access must always require a fresh sign-in.
            revoke_all_for_account(account)
            actor = request.login_account
            LoginAudit.objects.create(
                event=f"enrolment_{action}", account_id=account.pk, email=account.email,
                succeeded=True, ip_address=client_ip(request), user_agent=user_agent(request),
                reason=f"{'Access restored' if active else REASONS[reason]} by {actor.email} (account {actor.pk})",
            )
    except (EnrolmentUser.DoesNotExist, LoginAccount.DoesNotExist):
        return _error("No dedicated learner login was found.", 404)
    except LoginAccount.MultipleObjectsReturned:
        return _error("An administrator must check this learner’s linked accounts.", 409)
    except DatabaseError:
        return _error("Could not update LMS access. Refresh the directory and try again.", 503)
    return JsonResponse({"id": str(pk), "lmsAccess": "enabled" if active else "suspended"})
