"""Read models for the Super Admin console — /login_api/admin/*.

Why this module exists
----------------------
The admin workspace used to render entirely from fixtures in the SPA: invented
tenants, invented integrations, invented delivery counts. Nothing on those
screens could be acted on, because nothing on them came from a table. These
endpoints replace the fixtures with the platform's own records, so every number
the console shows is one somebody can go and verify.

Scope is deliberately narrow: **counts and lists that already exist**. Where the
platform has no concept — there is one provider, not a tenant estate; there is no
rules engine behind "automations" — the answer is to delete the screen, not to
invent an endpoint. So the surface here is small on purpose:

    GET  /login_api/admin/overview/    headline counts across login + enrolment
    GET  /login_api/admin/accounts/    sign-in accounts, filterable, paginated
    POST /login_api/admin/accounts/<id>/   suspend / restore / unlock /
                                           resend-invitation / send-password-reset /
                                           delete (staff accounts only)
    GET  /login_api/admin/audit/       login."Login_audit", filterable, paginated
    GET  /login_api/admin/roles/       the four real roles + live member counts
    GET  /login_api/admin/email-log/   invitation + reset delivery attempts
    GET  /login_api/admin/system/      subsystem readiness (no secret values)
    GET  /login_api/admin/documents/   enrolment."Enrolment_Documents", paginated
    GET  /login_api/admin/curriculum/  programmes and cohorts with enrolment counts

Everything is ``require_role("admin")``: these read across every learner, every
employer and the whole auth audit, which is a strictly wider blast radius than
``staff_only`` is meant to cover.

Aggregates use raw SQL on the ``enrolment`` connection rather than the ORM. The
counts span four schemas (``login``, ``enrolment``, ``curriculum``, ``Learner``)
whose tables are all ``managed = False`` and have no FKs between them, so there
is no join for the ORM to express. One round trip of scalar subqueries also beats
a dozen ``.count()`` calls over a Neon connection with real latency.

Statements use a savepoint when the caller is already inside a transaction —
see ``_isolated_database_call``. In normal autocommit requests a failed
statement is already isolated, so avoiding a redundant ``BEGIN``/``COMMIT``
removes two Neon round trips per dashboard section.

This module is now a compatibility facade. The endpoints and their helpers live
in ``login/admin_console/{domain,infrastructure,api}/`` and are re-exported here,
so ``login/urls.py`` and the tests keep using ``login.platform_admin``.
``curriculum`` stays below because ``login/test_id_curriculum_merge_no_db.py`` reads
it from this file. ``forward_attribute_writes`` passes a patch on this module
(``connections``, ``_scalars``...) on to the moved code. Every ``require_role`` and
CSRF gate moved unchanged.
"""
from __future__ import annotations

import json  # noqa: F401 - platform_admin stays the patch point

from django.db import DatabaseError, IntegrityError, connections, transaction  # noqa: F401 - platform_admin stays the patch point
from django.http import JsonResponse  # noqa: F401 - platform_admin stays the patch point
from django.utils import timezone  # noqa: F401 - platform_admin stays the patch point
from django.views.decorators.csrf import csrf_exempt  # noqa: F401 - platform_admin stays the patch point
from django.views.decorators.http import require_GET, require_POST  # noqa: F401 - platform_admin stays the patch point

from curriculum_api.programme_name_sql import programme_name_sql  # noqa: F401 - platform_admin stays the patch point

from . import email_azure  # noqa: F401 - platform_admin stays the patch point
from .identity import permissions_for  # noqa: F401 - platform_admin stays the patch point
from .models import (  # noqa: F401 - platform_admin stays the patch point
    EVENT_LOGIN,
    ROLE_ADMIN,
    ROLE_EMPLOYER,
    ROLE_LEARNER,
    ROLE_STAFF,
    Invitation,
    LoginAccount,
    LoginAudit,
    PasswordReset,
)
from .permissions import require_role  # noqa: F401 - platform_admin stays the patch point
from .security import client_ip, user_agent  # noqa: F401 - platform_admin stays the patch point
from .services import sync_account  # noqa: F401 - platform_admin stays the patch point
from login.admin_console.domain.console_rules import (  # noqa: F401 - platform_admin stays the patch point
    CANONICAL_ACTIVE_LEARNER_PREDICATE,
    CANONICAL_DELIVERY_COUNTS_SQL,
    CANONICAL_INACTIVE_LEARNER_PREDICATE,
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    _ELEVATED_EVENTS,
    _ROLE_DESCRIPTIONS,
    _ROLE_ORDER,
    _ROLE_SOURCES,
    _SUBSYSTEMS,
    _iso,
    _sanitized_layout_config,
)
from login.admin_console.domain.report_drills import (  # noqa: F401 - platform_admin stays the patch point
    DRILL_LIMIT,
    DRILL_METRICS,
    _drill_count_sql,
    _drill_rows_sql,
    _drill_value,
)
from login.admin_console.infrastructure.console_reads import (  # noqa: F401 - platform_admin stays the patch point
    _isolated_database_call,
    _optional_rows,
    _optional_scalars,
    _rows,
    _scalars,
    _scalars_or_raise,
)
from login.admin_console.infrastructure.account_maps import (  # noqa: F401 - platform_admin stays the patch point
    _learner_type_map,
    _row_extras,
    _staff_access_map,
)
from login.admin_console.api.responses import (  # noqa: F401 - platform_admin stays the patch point
    _error,
    _json_dict,
    _paging,
    _reject_cross_site,
)
from login.admin_console.api.overview_views import (  # noqa: F401 - platform_admin stays the patch point
    overview,
    system,
)
from login.admin_console.api.account_views import (  # noqa: F401 - platform_admin stays the patch point
    _account_json,
    _delete_staff_account,
    account_action,
    accounts,
)
from login.admin_console.api.audit_views import (  # noqa: F401 - platform_admin stays the patch point
    audit,
    email_acknowledge,
    email_log,
    roles,
)
from login.admin_console.api.record_views import (  # noqa: F401 - platform_admin stays the patch point
    certificate_template,
    documents,
    report_drill,
)


# ---------------------------------------------------------------------------
# Curriculum
# ---------------------------------------------------------------------------

@require_GET
@require_role(ROLE_ADMIN)
def curriculum(request):
    """Programmes and cohorts, each with how many learners are actually on it.

    The counts come from ``enrolment."Created_users"`` rather than the curriculum
    tables, because a programme existing and a programme being used are different
    facts and the console should show both — an authored programme with no
    learners is exactly the thing worth noticing.
    """
    # Learners link to a programme by programme_id; Created_users no longer
    # carries the "Programme" name column.
    error, programmes = _optional_rows(
        '''SELECT p.name AS name,
                  (SELECT count(*) FROM curriculum.cohorts c
                     WHERE c.programme_id = p.programme_id)
                                                                    AS cohort_count,
                  (SELECT count(*) FROM curriculum.modules m
                     WHERE m.programme_id = p.programme_id)         AS module_count,
                  (SELECT count(*) FROM enrolment."Created_users" u
                     WHERE u.programme_id = p.programme_id)         AS learner_count
           FROM (SELECT DISTINCT COALESCE(NULLIF(name,''), programme_id) AS name, programme_id
                 FROM curriculum.programmes
                 WHERE lower(btrim(coalesce(status, ''))) <> 'inactive') p
           WHERE p.name IS NOT NULL
           ORDER BY p.name'''
    )

    programme_filter = (request.GET.get("programme") or "").strip()
    cohort_sql = '''
        SELECT c.cohort_name AS name,
               COALESCE(NULLIF(''' + programme_name_sql('c') + ''',''), c.programme_id) AS programme,
               (SELECT count(*) FROM enrolment."Created_users" u
                  WHERE u.cohort_id = c.cohort_id)     AS learner_count,
               min(c.start_date) AS start_date, max(c.end_date) AS end_date
        FROM curriculum.cohorts c
        WHERE c.cohort_name IS NOT NULL AND c.cohort_name <> ''
    '''
    params = []
    if programme_filter:
        cohort_sql += " AND (" + programme_name_sql('c') + " = %s OR c.programme_id = %s)"
        params += [programme_filter, programme_filter]
    # Cohort IDs distinguish namesakes; programme labels come from their IDs.
    cohort_sql += " GROUP BY c.cohort_name, c.cohort_id, c.programme_id ORDER BY c.cohort_name"
    # Cohort dates are optional columns on some deployments; the programme list
    # is still worth returning without them.
    _, cohorts = _optional_rows(cohort_sql, params)

    return JsonResponse({
        "available": error is None,
        "error": error,
        "programmes": [{
            "name": r["name"],
            "cohorts": r["cohort_count"],
            "modules": r["module_count"],
            "learners": r["learner_count"],
        } for r in programmes],
        "cohorts": [{
            "name": r["name"],
            "programme": r["programme"],
            "learners": r["learner_count"],
            "startDate": _iso(r["start_date"]) if r.get("start_date") else None,
            "endDate": _iso(r["end_date"]) if r.get("end_date") else None,
        } for r in cohorts],
    })


from .admin_console.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("admin_console",))
