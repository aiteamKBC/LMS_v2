"""Headline counts and subsystem readiness.

Moved from login/platform_admin.py unchanged.
"""
from django.db import DatabaseError, connections, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from login import email_azure
from login.admin_console.domain.console_rules import (
    CANONICAL_DELIVERY_COUNTS_SQL,
    _SUBSYSTEMS,
    _iso,
)
from login.admin_console.infrastructure.console_reads import _optional_scalars, _scalars_or_raise
from login.models import EVENT_LOGIN, ROLE_ADMIN, ROLE_EMPLOYER, ROLE_LEARNER, ROLE_STAFF
from login.permissions import require_role


@require_GET
@require_role(ROLE_ADMIN)
def overview(request):
    """Headline platform counts, all from real tables.

    Grouped by the schema each number comes from so the SPA can drop a whole
    section when its source is unavailable rather than rendering zeros — a zero
    and an unknown mean very different things on a control console.
    """
    now = timezone.now()

    # --- login schema: accounts, sessions, invitations -------------------
    # Savepointed like the rest: if this fails, the connection must survive for
    # the sections below (and for the session lookup on the way out).
    try:
        accounts = _scalars_or_raise(
            """
            SELECT
              (SELECT count(*) FROM login."Login_accounts")                                   AS total,
              (SELECT count(*) FROM login."Login_accounts" WHERE "Is_active")                 AS active,
              (SELECT count(*) FROM login."Login_accounts" WHERE NOT "Is_active")             AS suspended,
              (SELECT count(*) FROM login."Login_accounts" WHERE "Password_hash" <> '')       AS with_password,
              (SELECT count(*) FROM login."Login_accounts"
                 WHERE "Locked_until" IS NOT NULL AND "Locked_until" > now())                 AS locked,
              (SELECT count(*) FROM login."Login_accounts" WHERE "Role" = 'admin')            AS admins,
              (SELECT count(*) FROM login."Login_accounts" WHERE "Role" = 'staff')            AS staff,
              (SELECT count(*) FROM login."Login_accounts" WHERE "Role" = 'employer')         AS employers,
              (SELECT count(*) FROM login."Login_accounts" WHERE "Role" = 'learner')          AS learners,
              (SELECT count(*) FROM login."Login_accounts"
                 WHERE "Last_login_at" IS NOT NULL AND "Last_login_at" > now() - interval '30 days')
                                                                                              AS active_30d,
              (SELECT count(*) FROM login."Login_sessions"
                 WHERE "Revoked_at" IS NULL AND "Expires_at" > now())                         AS live_sessions,
              (SELECT count(*) FROM login."Invitations"
                 WHERE "Used_at" IS NULL AND "Expires_at" > now())                            AS pending_invites,
              (SELECT count(*) FROM login."Invitations"
                 WHERE "Used_at" IS NULL AND "Expires_at" <= now())                           AS expired_invites,
              -- Acknowledged failures are excluded on purpose: this figure drives
              -- the dashboard's attention strip, and an administrator who has
              -- dealt with a bounce should not be told about it for ever. The
              -- row keeps its Send_error; only the alert goes away.
              (SELECT count(*) FROM login."Invitations"
                 WHERE "Send_error" IS NOT NULL AND "Acknowledged_at" IS NULL)               AS failed_invites
            """
        )
        login_ok = True
        login_error = None
    except DatabaseError as exc:
        accounts, login_ok, login_error = {}, False, str(exc)

    # --- login audit: 24h authentication activity ------------------------
    audit = _optional_scalars(
        """
        SELECT
          (SELECT count(*) FROM login."Login_audit" WHERE "Created_at" > now() - interval '24 hours')
                                                                                    AS events_24h,
          (SELECT count(*) FROM login."Login_audit"
             WHERE "Event" = %s AND "Succeeded" AND "Created_at" > now() - interval '24 hours')
                                                                                    AS signins_24h,
          (SELECT count(*) FROM login."Login_audit"
             WHERE "Event" = %s AND NOT "Succeeded" AND "Created_at" > now() - interval '24 hours')
                                                                                    AS failed_signins_24h,
          (SELECT count(DISTINCT "Account_id") FROM login."Login_audit"
             WHERE "Event" = %s AND "Succeeded" AND "Created_at" > now() - interval '7 days')
                                                                                    AS distinct_signins_7d
        """,
        [EVENT_LOGIN, EVENT_LOGIN, EVENT_LOGIN],
    )

    # --- enrolment schema: the people themselves -------------------------
    # NOTE: Created_users." Status" genuinely has a leading space in the column
    # name (see learner_api.models.EnrolmentUser). Quoted exactly, not trimmed.
    people = _optional_scalars(
        """
        SELECT
          (SELECT count(*) FROM enrolment."Created_users")                                    AS learners_total,
          (SELECT count(*) FROM enrolment."Created_users" WHERE "Learner_type" = 'apprenticeship')
                                                                                              AS apprenticeship,
          (SELECT count(*) FROM enrolment."Created_users" WHERE "Learner_type" = 'commercial')
                                                                                              AS commercial,
          (SELECT count(*) FROM enrolment."Created_users" WHERE lower(coalesce(" Status", '')) = 'active')
                                                                                              AS learners_active,
          (SELECT count(*) FROM enrolment."Staff_users")                                      AS staff_total,
          (SELECT count(*) FROM enrolment."Employers")                                        AS employers_total,
          (SELECT count(*) FROM enrolment."Organisations")                                    AS organisations_total
        """
    )

    documents = _optional_scalars(
        """
        SELECT
          (SELECT count(*) FROM enrolment."Enrolment_Documents")                              AS total,
          (SELECT count(DISTINCT "Doc_type") FROM enrolment."Enrolment_Documents")            AS doc_types,
          (SELECT count(*) FROM enrolment."Enrolment_Documents" WHERE "Signed")               AS signed,
          (SELECT count(*) FROM enrolment."Enrolment_Documents"
             WHERE "Generated_at" > now() - interval '30 days')                               AS last_30d
        """
    )

    curriculum_counts = _optional_scalars(
        """
        SELECT
          (SELECT count(DISTINCT name) FROM curriculum.programmes
             WHERE lower(btrim(coalesce(status, ''))) <> 'inactive')                          AS programmes,
          (SELECT count(DISTINCT cohort_name) FROM curriculum.cohorts
             WHERE cohort_name IS NOT NULL AND cohort_name <> '')                             AS cohorts,
          (SELECT count(*) FROM curriculum.modules)                                           AS modules
        """
    )

    # Learner.learners is the required canonical delivery relation. Preserve
    # the section-level availability contract, but surface a real schema/query
    # failure instead of silently converting it into a zero.
    try:
        delivery = _scalars_or_raise(CANONICAL_DELIVERY_COUNTS_SQL)
        delivery_error = None
    except DatabaseError as exc:
        delivery = {}
        delivery_error = str(exc)

    return JsonResponse({
        "generatedAt": _iso(now),
        "accounts": {
            "available": login_ok,
            "error": login_error,
            "total": accounts.get("total", 0),
            "active": accounts.get("active", 0),
            "suspended": accounts.get("suspended", 0),
            "withPassword": accounts.get("with_password", 0),
            # An account that exists but has never set a password is an
            # invitation that was never completed — worth surfacing separately
            # from "suspended", because the fix is different.
            "neverSignedIn": max(accounts.get("total", 0) - accounts.get("with_password", 0), 0),
            "locked": accounts.get("locked", 0),
            "activeLast30d": accounts.get("active_30d", 0),
            "liveSessions": accounts.get("live_sessions", 0),
            "byRole": {
                ROLE_ADMIN: accounts.get("admins", 0),
                ROLE_STAFF: accounts.get("staff", 0),
                ROLE_EMPLOYER: accounts.get("employers", 0),
                ROLE_LEARNER: accounts.get("learners", 0),
            },
        },
        "invitations": {
            "pending": accounts.get("pending_invites", 0),
            "expired": accounts.get("expired_invites", 0),
            "failed": accounts.get("failed_invites", 0),
        },
        "authActivity": {
            "available": bool(audit),
            "events24h": audit.get("events_24h", 0),
            "signIns24h": audit.get("signins_24h", 0),
            "failedSignIns24h": audit.get("failed_signins_24h", 0),
            "distinctSignIns7d": audit.get("distinct_signins_7d", 0),
        },
        "people": {
            "available": bool(people),
            "learners": people.get("learners_total", 0),
            "apprenticeship": people.get("apprenticeship", 0),
            "commercial": people.get("commercial", 0),
            "learnersActive": people.get("learners_active", 0),
            "staff": people.get("staff_total", 0),
            "employers": people.get("employers_total", 0),
            "organisations": people.get("organisations_total", 0),
        },
        "documents": {
            "available": bool(documents),
            "total": documents.get("total", 0),
            "docTypes": documents.get("doc_types", 0),
            "signed": documents.get("signed", 0),
            "last30d": documents.get("last_30d", 0),
        },
        "curriculum": {
            "available": bool(curriculum_counts),
            "programmes": curriculum_counts.get("programmes", 0),
            "cohorts": curriculum_counts.get("cohorts", 0),
            "modules": curriculum_counts.get("modules", 0),
        },
        "delivery": {
            "available": bool(delivery),
            "error": delivery_error,
            "activeLearners": delivery.get("active_learners", 0),
            "inactiveLearners": delivery.get("inactive_learners", 0),
        },
    })


@require_GET
@require_role(ROLE_ADMIN)
def system(request):
    """Readiness of each subsystem this deployment actually depends on.

    Replaces the old integrations screen's invented Aptem / Power BI / DocuSign /
    CRM tiles. A subsystem is "configured" when its settings are present — that
    is a fact this process can establish without making a call to anyone; it is
    not a claim that the remote end is healthy, and the SPA labels it as such.
    """
    import os

    checks = []
    for key, name, purpose, env_vars in _SUBSYSTEMS:
        if key == "database":
            try:
                with transaction.atomic(using="enrolment"):
                    with connections["enrolment"].cursor() as cur:
                        cur.execute("SELECT 1")
                        cur.fetchone()
                configured, detail = True, "Connected"
            except DatabaseError as exc:
                configured, detail = False, str(exc)[:200]
        elif key == "email":
            configured = email_azure.is_configured()
            detail = "Configured" if configured else f"Missing: {', '.join(email_azure.missing_settings())}"
        else:
            configured = any(os.environ.get(v, "").strip() for v in env_vars)
            detail = "Configured" if configured else f"Not set: {' or '.join(env_vars)}"

        checks.append({
            "id": key,
            "name": name,
            "purpose": purpose,
            "configured": configured,
            "detail": detail,
        })

    return JsonResponse({
        "generatedAt": _iso(timezone.now()),
        "checks": checks,
        "configuredCount": sum(1 for c in checks if c["configured"]),
        "totalCount": len(checks),
    })
