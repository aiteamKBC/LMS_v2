"""Sign-in accounts: list them and act on one (suspend, restore, unlock, resend, reset, delete staff).

Moved from login/platform_admin.py unchanged.
"""
import json

from django.db import DatabaseError, IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from login.admin_console.api.responses import _error, _paging, _reject_cross_site
from login.admin_console.domain.console_rules import _iso
from login.admin_console.infrastructure.account_maps import _row_extras
from login.models import LoginAccount, LoginAudit, ROLE_ADMIN
from login.permissions import require_role
from login.security import client_ip, user_agent
from login.services import sync_account


def _account_json(account, now, extras=None):
    locked = bool(account.locked_until and account.locked_until > now)
    extras = extras or {}
    return {
        # The staff access grant, so the console can show and edit it without a
        # second request per row. "" for non-staff subjects and for staff whose
        # access has not been set yet.
        "access": (extras.get("access", {}).get(account.subject_id) or {}).get("access", "")
        if account.subject_type == "staff" else "",
        # Every grant the account holds, so a row can show more than one badge
        # for somebody who both coaches and teaches.
        "accesses": (extras.get("access", {}).get(account.subject_id) or {}).get("accesses", [])
        if account.subject_type == "staff" else [],
        # Which of the two learner kinds this is, so the console can link to the
        # right record board. "" for staff and employers, who have no kind.
        "learnerType": extras.get("learner_type", {}).get(account.subject_id, "")
        if account.subject_type == "learner" else "",
        "id": account.id,
        "email": account.email,
        "displayName": account.display_name or "",
        "role": account.role,
        "subjectType": account.subject_type,
        "subjectId": account.subject_id,
        "isActive": account.is_active,
        "hasPassword": bool(account.password_hash),
        "locked": locked,
        "lockedUntil": _iso(account.locked_until),
        "failedAttempts": account.failed_attempts,
        "lastLoginAt": _iso(account.last_login_at),
        "lastLoginIp": account.last_login_ip,
        "passwordSetAt": _iso(account.password_set_at),
        "createdAt": _iso(account.created_at),
        # Derived so the table can badge a row without four client-side rules.
        "status": (
            "suspended" if not account.is_active
            else "locked" if locked
            else "invited" if not account.password_hash
            else "active"
        ),
    }


@require_GET
@require_role(ROLE_ADMIN)
def accounts(request):
    """List sign-in accounts.

    Filters: ``role``, ``status`` (active|suspended|locked|invited), ``q`` over
    email and display name. This is the only place in the product that shows who
    can actually sign in — the user directory elsewhere lists *people*, which is
    a different set: a learner with no invitation has a row there and none here.
    """
    page, size = _paging(request)
    qs = LoginAccount.objects.all()

    role = (request.GET.get("role") or "").strip().lower()
    if role:
        qs = qs.filter(role=role)

    term = (request.GET.get("q") or "").strip()
    if term:
        from django.db.models import Q
        qs = qs.filter(Q(email__icontains=term) | Q(display_name__icontains=term))

    now = timezone.now()
    status = (request.GET.get("status") or "").strip().lower()
    if status == "active":
        qs = qs.filter(is_active=True).exclude(password_hash="")
    elif status == "suspended":
        qs = qs.filter(is_active=False)
    elif status == "invited":
        qs = qs.filter(password_hash="")
    elif status == "locked":
        qs = qs.filter(locked_until__gt=now)

    try:
        with transaction.atomic(using="enrolment"):
            total = qs.count()
            rows = list(qs.order_by("-id")[(page - 1) * size: page * size])
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    extras = _row_extras(rows)
    return JsonResponse({
        "count": total,
        "page": page,
        "pageSize": size,
        "results": [_account_json(a, now, extras) for a in rows],
    })


@csrf_exempt
@require_POST
@require_role(ROLE_ADMIN)
def account_action(request, pk):
    """Suspend, restore, unlock, delete, or re-send an account's onboarding mail.

    The writes the console legitimately owns. Deliberately *not* here:
    changing an account's role. Role is recomputed from the person's enrolment
    row by ``identity.ensure_account`` on every request, so a value written here
    would be silently reverted — the honest place to change it is the staff form.
    """
    blocked = _reject_cross_site(request)
    if blocked:
        return blocked

    try:
        payload = json.loads(request.body.decode("utf-8")) if request.body else {}
    except (ValueError, UnicodeDecodeError) as exc:
        return _error(f"Invalid JSON body: {exc}", 400)
    if not isinstance(payload, dict):
        return _error("Request body must be a JSON object.", 400)

    action = (payload.get("action") or "").strip().lower()
    if action not in {
        "suspend",
        "restore",
        "unlock",
        "resend-invitation",
        "send-password-reset",
        "add-learner-record",
        "delete",
    }:
        return _error(
            "action must be one of: suspend, restore, unlock, resend-invitation, "
            "send-password-reset, add-learner-record, delete.",
            400,
        )

    try:
        account = LoginAccount.objects.filter(pk=pk).first()
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)
    if account is None:
        return _error("Account not found.", 404)

    actor = getattr(request, "login_account", None)

    if action == "resend-invitation":
        if account.subject_type == "learner" and not account.is_active:
            return _error("Restore LMS access before sending a learner invitation.", 409)
        # Re-issue and re-send. `send_invitation` supersedes any earlier unused
        # invitation, so the previous link dies rather than leaving two live —
        # the same guarantee the original send made.
        #
        # Offered from the access log because that is where a failed send is
        # actually noticed: a transient DNS or mail outage leaves an
        # "Invitation sent — failed" row and an account nobody can reach, and
        # re-running the creation form would be the wrong fix.
        if account.password_set_at:
            return _error(
                "That account has already set a password — send a password reset instead.",
                400,
                code="already_onboarded",
            )
        # Re-read the address from the person's own record first. The account
        # holds a copy, and a copy taken before somebody's email was corrected
        # is exactly the address a re-send must not use. Best-effort: a record
        # that cannot be resolved leaves the account as it stands.
        refreshed = sync_account(account.subject_type, account.subject_id)
        if refreshed is not None:
            account = refreshed

        try:
            from login.invitations import send_invitation

            _, sent, detail = send_invitation(
                account,
                invited_by=actor.email if actor else "admin",
                ip=client_ip(request),
                user_agent=user_agent(request),
            )
        except DatabaseError as exc:
            return _error(f"Database error: {exc}", 502)

        if not sent:
            # Reported as a failure so the console can say so plainly; the
            # invitation row exists either way and can be re-sent again.
            return _error(
                f"Could not send the invitation: {detail}", 502, code="send_failed"
            )
        return JsonResponse({
            "ok": True,
            "resent": True,
            "sentTo": account.email,
            "account": _account_json(account, timezone.now(), _row_extras([account])),
        })
    if action == "add-learner-record":
        # Also a learner. Creates the enrolment record and nothing else: the
        # account they already have is reused, so there is one password and one
        # identity, and the Learner workspace appears beside their existing one.
        #
        # A SECOND login account on the same address would look tidier and would
        # break sign-in: identity.account_for_email returns None once an address
        # has two active accounts, and password login, SSO and password reset
        # all depend on it. See login.learner_enrolment.
        from login.learner_enrolment import EnrolmentError, add_learner_record

        try:
            learner = add_learner_record(
                account,
                programme=payload.get("programme") or "",
                cohort=payload.get("cohort") or "",
                group=payload.get("group") or "",
                learner_type=payload.get("learnerType") or "",
                created_by=actor.email if actor else "admin",
            )
        except EnrolmentError as exc:
            return _error(str(exc), 400, code="cannot_add_learner")
        except DatabaseError as exc:
            return _error(f"Database error: {exc}", 502)

        # The same trail the other administrative actions leave: this one
        # creates a person's enrolment record, so who did it is worth keeping.
        try:
            with transaction.atomic(using="enrolment"):
                LoginAudit.objects.create(
                    event="admin_add_learner_record",
                    email=account.email,
                    account_id=account.id,
                    succeeded=True,
                    reason=f"enrolment id {learner.pk}"
                           + (f" by {actor.email}" if actor else " by admin"),
                    ip_address=client_ip(request),
                    user_agent=user_agent(request),
                )
        except DatabaseError:
            pass

        return JsonResponse({
            "account": _account_json(account, timezone.now(), _row_extras([account])),
            "learnerRecordId": learner.pk,
        })

    if action == "send-password-reset":
        # The counterpart to resend-invitation, and the two are mutually
        # exclusive: an invitation sets the first password, a reset replaces one
        # that already exists. The console shows whichever applies, and this
        # guard is what makes that more than a UI convention.
        #
        # Not routed through the public forgot-password endpoint on purpose.
        # That one answers with a deliberately uniform 200 so it cannot be used
        # to discover which addresses have accounts, and it is throttled per
        # address — both right for an anonymous caller, both wrong here, where an
        # authenticated admin has already been shown the account and needs to
        # know whether the mail actually went out.
        if not account.password_set_at:
            return _error(
                "That account has not set a password yet — resend the invitation "
                "instead.",
                400,
                code="not_onboarded",
            )
        try:
            from login.invitations import send_reset

            _, sent, detail = send_reset(
                account,
                ip=client_ip(request),
                user_agent=user_agent(request),
            )
        except DatabaseError as exc:
            return _error(f"Database error: {exc}", 502)

        if not sent:
            return _error(
                f"Could not send the password reset: {detail}", 502, code="send_failed"
            )
        return JsonResponse({
            "ok": True,
            "resetSent": True,
            "sentTo": account.email,
            "account": _account_json(account, timezone.now(), _row_extras([account])),
        })

    if action == "delete":
        return _delete_staff_account(request, account, actor)

    # An admin suspending themselves would lock the console's own door with no
    # way back through the UI. Cheap guard, and the failure mode is expensive.
    if action == "suspend" and actor is not None and actor.id == account.id:
        return _error("You cannot suspend your own account.", 400, code="self_suspend")

    if action == "suspend":
        account.is_active = False
        fields = ["is_active"]
        # Sessions outlive the flag otherwise: authenticate_request checks the
        # account, but revoking here makes the effect immediate and auditable.
        try:
            with transaction.atomic(using="enrolment"):
                account.sessions.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
        except DatabaseError:
            pass
    elif action == "restore":
        account.is_active = True
        account.failed_attempts = 0
        account.locked_until = None
        fields = ["is_active", "failed_attempts", "locked_until"]
    else:  # unlock
        account.failed_attempts = 0
        account.locked_until = None
        fields = ["failed_attempts", "locked_until"]

    try:
        account.save(update_fields=fields)
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    # Recorded in the same trail as sign-ins, so an admin action and its effect
    # sit next to each other when somebody asks why an account stopped working.
    try:
        with transaction.atomic(using="enrolment"):
            LoginAudit.objects.create(
                event=f"admin_{action}",
                email=account.email,
                account_id=account.id,
                succeeded=True,
                reason=f"by {actor.email}" if actor else "by admin",
                ip_address=client_ip(request),
                user_agent=user_agent(request),
            )
    except DatabaseError:
        pass

    return JsonResponse({"account": _account_json(account, timezone.now(), _row_extras([account]))})


def _delete_staff_account(request, account, actor):
    """Remove a staff member: their sign-in account and their Staff_users row.

    Both go, in one transaction. Deleting only the login account would leave the
    person in the directory, one "Send invitation" away from coming back; deleting
    only the staff row would leave an account that resolves to nobody.

    Staff only. A learner's account sits on an enrolment record with a compliance
    trail, and an employer's on the employer record — neither is removed from a
    sign-in console. Sessions, invitations and password resets go with the
    account (ON DELETE CASCADE). Anything else that still points at it — personal
    study records, for one — makes the delete fail, and the answer is to suspend.
    """
    from learner_api.models import StaffUser

    if account.subject_type != "staff":
        return _error("Only staff accounts can be deleted here.", 400, code="not_staff")
    # Same reasoning as the self-suspend guard, and this one cannot be undone.
    if actor is not None and actor.id == account.id:
        return _error("You cannot delete your own account.", 400, code="self_delete")

    account_id, email, staff_id = account.id, account.email, account.subject_id
    try:
        with transaction.atomic(using="enrolment"):
            StaffUser.objects.filter(pk=staff_id).delete()
            account.delete()
    except IntegrityError:
        return _error(
            "This account still has records linked to it, so it cannot be deleted. "
            "Suspend it instead.",
            409,
            code="has_linked_records",
        )
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    # The row the audit entry describes is gone, so the entry carries the email
    # and the staff id — enough to say who was removed and by whom.
    try:
        with transaction.atomic(using="enrolment"):
            LoginAudit.objects.create(
                event="admin_delete",
                email=email,
                account_id=account_id,
                succeeded=True,
                reason=f"staff id {staff_id}"
                       + (f" by {actor.email}" if actor else " by admin"),
                ip_address=client_ip(request),
                user_agent=user_agent(request),
            )
    except DatabaseError:
        pass

    return JsonResponse({"deleted": True, "id": account_id})
