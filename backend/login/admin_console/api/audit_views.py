"""The login audit, the roles with live member counts, and the email delivery log.

Moved from login/platform_admin.py unchanged.
"""
import json

from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from login import email_azure
from login.admin_console.api.responses import _error, _paging, _reject_cross_site
from login.admin_console.domain.console_rules import (
    _ELEVATED_EVENTS,
    _ROLE_DESCRIPTIONS,
    _ROLE_ORDER,
    _ROLE_SOURCES,
    _iso,
)
from login.admin_console.infrastructure.console_reads import _optional_scalars
from login.identity import permissions_for
from login.models import (
    EVENT_LOGIN,
    Invitation,
    LoginAccount,
    LoginAudit,
    PasswordReset,
    ROLE_ADMIN,
)
from login.permissions import require_role
from login.security import client_ip, user_agent


@require_GET
@require_role(ROLE_ADMIN)
def audit(request):
    """The authentication audit trail — login."Login_audit", newest first.

    Filters: ``event``, ``outcome`` (success|failure), ``q`` over email, ``days``.
    This is a real append-only log: failed attempts against addresses with no
    account are in here too, which is exactly what makes it worth reading.
    """
    page, size = _paging(request)
    qs = LoginAudit.objects.all()

    event = (request.GET.get("event") or "").strip()
    if event:
        qs = qs.filter(event=event)

    outcome = (request.GET.get("outcome") or "").strip().lower()
    if outcome == "success":
        qs = qs.filter(succeeded=True)
    elif outcome == "failure":
        qs = qs.filter(succeeded=False)

    term = (request.GET.get("q") or "").strip()
    if term:
        qs = qs.filter(email__icontains=term)

    try:
        days = int(request.GET.get("days", 0))
    except (TypeError, ValueError):
        days = 0
    if days > 0:
        qs = qs.filter(created_at__gt=timezone.now() - timezone.timedelta(days=days))

    try:
        with transaction.atomic(using="enrolment"):
            total = qs.count()
            rows = list(qs.order_by("-id")[(page - 1) * size: page * size])
            # Drives the filter dropdown from what the log actually contains, so
            # a new event name never needs a matching change in the SPA.
            events = sorted(LoginAudit.objects.values_list("event", flat=True).distinct())
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    return JsonResponse({
        "count": total,
        "page": page,
        "pageSize": size,
        "eventTypes": events,
        "results": [{
            "id": r.id,
            "event": r.event,
            "email": r.email,
            "accountId": r.account_id,
            "succeeded": r.succeeded,
            "reason": r.reason,
            "ipAddress": r.ip_address,
            "userAgent": r.user_agent,
            "createdAt": _iso(r.created_at),
            "severity": (
                "critical" if not r.succeeded and r.event == EVENT_LOGIN
                else "warning" if r.event in _ELEVATED_EVENTS or not r.succeeded
                else "info"
            ),
        } for r in rows],
    })


@require_GET
@require_role(ROLE_ADMIN)
def roles(request):
    """The real roles, their permissions and live member counts.

    There is no role editor because there is no role table: ``require_role`` and
    ``_PERMISSIONS`` in ``identity.py`` are the authority, and a screen that let
    an admin "create a role" would produce a value nothing in the codebase
    checks. So this endpoint reports; it does not configure.
    """
    counts = {}
    try:
        with transaction.atomic(using="enrolment"):
            for role in _ROLE_ORDER:
                base = LoginAccount.objects.filter(role=role)
                counts[role] = {
                    "total": base.count(),
                    "active": base.filter(is_active=True).exclude(password_hash="").count(),
                    "invited": base.filter(password_hash="").count(),
                    "suspended": base.filter(is_active=False).count(),
                }
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    # Every permission any role holds — the columns of the console's matrix.
    all_permissions = sorted({p for role in _ROLE_ORDER for p in permissions_for(role)})

    return JsonResponse({
        "generatedAt": _iso(timezone.now()),
        "permissions": all_permissions,
        "results": [{
            "id": role,
            "name": role.capitalize(),
            "description": _ROLE_DESCRIPTIONS[role],
            "source": _ROLE_SOURCES[role],
            "permissions": permissions_for(role),
            "counts": counts.get(role, {}),
        } for role in _ROLE_ORDER],
    })


@require_GET
@require_role(ROLE_ADMIN)
def email_log(request):
    """Every transactional email this platform sends, and whether it landed.

    The platform sends exactly two kinds of mail — invitations and password
    resets — and both tables record ``Sent_at`` and ``Send_error``. That is the
    whole delivery story, so this endpoint is the honest version of the old
    "notification delivery" panel with its invented SMS and WhatsApp channels.
    """
    page, size = _paging(request)
    status = (request.GET.get("status") or "").strip().lower()
    kind = (request.GET.get("kind") or "").strip().lower()

    def collect(model, label):
        if kind and kind != label:
            return []
        qs = model.objects.all()
        if status == "failed":
            # "Failed" means "still needs attention". Acknowledged failures have
            # their own filter rather than sitting in this one.
            qs = qs.filter(send_error__isnull=False, acknowledged_at__isnull=True)
        elif status == "acknowledged":
            qs = qs.filter(send_error__isnull=False, acknowledged_at__isnull=False)
        elif status == "delivered":
            qs = qs.filter(send_error__isnull=True, sent_at__isnull=False)
        elif status == "pending":
            qs = qs.filter(used_at__isnull=True)
        # Over-read to the end of the requested page so the merged, re-sorted
        # list below is still correct at the boundary without a UNION.
        return [{
            "id": f"{label}-{r.id}",
            "kind": label,
            "email": r.email,
            "accountId": r.account_id,
            "sentAt": _iso(r.sent_at),
            "usedAt": _iso(r.used_at),
            "expiresAt": _iso(r.expires_at),
            "createdAt": _iso(r.created_at),
            "error": r.send_error,
            "acknowledgedAt": _iso(r.acknowledged_at),
            "acknowledgedBy": r.acknowledged_by,
            # Acknowledged is checked before failed: it is a failure that has
            # been dealt with, and the badge should say the later thing.
            "status": (
                "acknowledged" if r.send_error and r.acknowledged_at
                else "failed" if r.send_error
                else "accepted" if r.used_at
                else "delivered" if r.sent_at
                else "queued"
            ),
            "_sort": r.created_at,
        } for r in qs.order_by("-id")[: page * size]]

    try:
        with transaction.atomic(using="enrolment"):
            merged = collect(Invitation, "invitation") + collect(PasswordReset, "reset")
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    stats = _optional_scalars(
        """
        SELECT
          (SELECT count(*) FROM login."Invitations" WHERE "Sent_at" IS NOT NULL)     AS invites_sent,
          (SELECT count(*) FROM login."Invitations" WHERE "Send_error" IS NOT NULL)  AS invites_failed,
          (SELECT count(*) FROM login."Password_resets" WHERE "Sent_at" IS NOT NULL) AS resets_sent,
          (SELECT count(*) FROM login."Password_resets" WHERE "Send_error" IS NOT NULL)
                                                                                     AS resets_failed,
          (SELECT count(*) FROM login."Invitations"
             WHERE "Send_error" IS NOT NULL AND "Acknowledged_at" IS NOT NULL)        AS invites_acked,
          (SELECT count(*) FROM login."Password_resets"
             WHERE "Send_error" IS NOT NULL AND "Acknowledged_at" IS NOT NULL)        AS resets_acked,
          (SELECT count(*) FROM login."Invitations"
             WHERE "Created_at" > now() - interval '30 days')                        AS invites_30d,
          (SELECT count(*) FROM login."Password_resets"
             WHERE "Created_at" > now() - interval '30 days')                        AS resets_30d
        """
    )

    merged.sort(key=lambda r: r["_sort"] or timezone.now(), reverse=True)
    window = merged[(page - 1) * size: page * size]
    for row in window:
        row.pop("_sort", None)

    sent = stats.get("invites_sent", 0) + stats.get("resets_sent", 0)
    # Two different questions, and conflating them would let one click rewrite
    # history: `failed` is everything that ever failed to send, which is what the
    # delivery rate is a statement about, while `outstanding` is what still needs
    # somebody's attention. Acknowledging moves a row between those, not out of
    # the first one.
    failed = stats.get("invites_failed", 0) + stats.get("resets_failed", 0)
    acknowledged = stats.get("invites_acked", 0) + stats.get("resets_acked", 0)

    return JsonResponse({
        "count": len(merged),
        "page": page,
        "pageSize": size,
        "stats": {
            "sent": sent,
            "failed": failed,
            "outstanding": max(failed - acknowledged, 0),
            "acknowledged": acknowledged,
            "last30d": stats.get("invites_30d", 0) + stats.get("resets_30d", 0),
            "invitations": stats.get("invites_sent", 0),
            "resets": stats.get("resets_sent", 0),
            # Null rather than a misleading 100% when nothing has been sent.
            "deliveryRate": round((sent - failed) / sent * 100, 1) if sent else None,
        },
        "transport": {
            "configured": email_azure.is_configured(),
            "missing": email_azure.missing_settings(),
        },
        "results": window,
    })


@csrf_exempt
@require_POST
@require_role(ROLE_ADMIN)
def email_acknowledge(request, kind, pk):
    """Mark one failed email as dealt with, or put it back.

    Body: ``{"acknowledged": true}`` (or false to undo).

    An invitation that could not be sent keeps its ``Send_error`` for ever, so
    until now the Super Admin dashboard raised an alert about it that nothing
    could clear — the administrator re-sent the invitation by hand and the banner
    stayed. This is how that alert is closed: the row is marked, not deleted,
    because the send really was attempted and this table is the record of what
    the platform tried to do. The delivery-rate figures still count it.

    Undo exists for the same reason the dashboard's dismissal can be undone: a
    misclick here would otherwise silence a real failure permanently, and there
    would be nowhere to see that it had happened.
    """
    blocked = _reject_cross_site(request)
    if blocked:
        return blocked

    model = {"invitation": Invitation, "reset": PasswordReset}.get(kind)
    if model is None:
        return _error(f"Unknown email kind: {kind!r}", 400)

    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return _error("Request body must be valid JSON.", 400)
    if not isinstance(payload, dict):
        return _error("Request body must be a JSON object.", 400)
    acknowledged = payload.get("acknowledged", True) is not False

    actor = getattr(request, "login_account", None)
    try:
        with transaction.atomic(using="enrolment"):
            row = model.objects.filter(pk=pk).first()
            if row is None:
                return _error("That email is no longer in the log.", 404)
            # Only a failure can be acknowledged. Acknowledging a delivered email
            # would record a decision about a problem that never existed.
            if not row.send_error:
                return _error("That email did not fail to send.", 400)

            row.acknowledged_at = timezone.now() if acknowledged else None
            row.acknowledged_by = (actor.email if actor else "admin") if acknowledged else None
            row.save(update_fields=["acknowledged_at", "acknowledged_by"])

            # Same trail as the other administrative actions: this one suppresses
            # a platform alert, so who did it is worth keeping.
            LoginAudit.objects.create(
                event="admin_email_ack" if acknowledged else "admin_email_unack",
                email=row.email,
                account_id=row.account_id,
                succeeded=True,
                reason=f"{kind} #{pk} by {actor.email if actor else 'admin'}",
                ip_address=client_ip(request),
                user_agent=user_agent(request),
            )
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    return JsonResponse({
        "id": f"{kind}-{pk}",
        "acknowledged": acknowledged,
        "acknowledgedAt": _iso(row.acknowledged_at),
        "acknowledgedBy": row.acknowledged_by,
        "status": "acknowledged" if acknowledged else "failed",
    })
