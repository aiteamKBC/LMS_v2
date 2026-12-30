"""Fixed rules of the Super Admin console: page sizes, the canonical learner predicates, role descriptions, elevated audit events, subsystems and certificate layout sanitising; no I/O.

Moved from login/platform_admin.py unchanged.
"""
from login.models import ROLE_ADMIN, ROLE_EMPLOYER, ROLE_LEARNER, ROLE_STAFF


#: Page size ceiling for the list endpoints. A console table is read by a human;
#: anything past this is an export job, not a page view.
MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 50
# ``lifecycle_status`` is the normalized ownership lifecycle while
# ``programme_status`` is the business programme stage. Existing Admin and
# Coach readers treat Active and Delivery as current delivery, but the fields
# must still agree: contradictory rows require reconciliation and must not be
# counted as active delivery.
CANONICAL_ACTIVE_LEARNER_PREDICATE = """
lower(btrim(coalesce(lifecycle_status, ''))) = lower(btrim(coalesce(programme_status, '')))
AND lower(btrim(coalesce(programme_status, ''))) IN ('active', 'delivery')
""".strip()
CANONICAL_INACTIVE_LEARNER_PREDICATE = (
    f"NOT ({CANONICAL_ACTIVE_LEARNER_PREDICATE})"
)
CANONICAL_DELIVERY_COUNTS_SQL = f"""
SELECT
  count(*) FILTER (WHERE {CANONICAL_ACTIVE_LEARNER_PREDICATE}) AS active_learners,
  count(*) FILTER (WHERE {CANONICAL_INACTIVE_LEARNER_PREDICATE}) AS inactive_learners
FROM "Learner".learners
"""


def _sanitized_layout_config(value):
    """Guard against a client accidentally spreading a JSON string into an
    object (`{...jsonText}`), which turns each character into its own
    "0", "1", "2"... key. A real layout config never has more than a
    handful of fields, so a dict that's mostly numeric-string keys is that
    corruption, not intentional data — drop it rather than storing and
    compounding a multi-megabyte blob on every future save.
    """
    if not isinstance(value, dict):
        return {}
    numeric_keys = sum(1 for key in value if isinstance(key, str) and key.isdigit())
    if numeric_keys > 20 and numeric_keys >= len(value) - 5:
        return {}
    return value


def _iso(value):
    return value.isoformat() if value else None


#: Events that describe something a human should look at twice. Used only to
#: colour the row; the audit table itself records no severity.
_ELEVATED_EVENTS = {"admin_suspend", "admin_restore", "admin_unlock", "password_changed"}
#: The four roles the platform actually authorises on, with what each is for.
#: Sourced from models.ROLE_CHOICES — this is a description of the real gate in
#: permissions.require_role, not a configurable RBAC store.
_ROLE_DESCRIPTIONS = {
    ROLE_ADMIN: "Full platform access, including account management and this console.",
    ROLE_STAFF: "Delivery and enrolment staff — learner and employer records, no account management.",
    ROLE_EMPLOYER: "Employer portal only — their own learners and documents to sign.",
    ROLE_LEARNER: "The learner's own record, plan, evidence and documents.",
}
#: Which staff positions collapse into which role, mirroring identity.py.
_ROLE_SOURCES = {
    ROLE_ADMIN: 'enrolment."Staff_users" with Position = Admin',
    ROLE_STAFF: 'enrolment."Staff_users" — every other position',
    ROLE_EMPLOYER: 'enrolment."Employers"',
    ROLE_LEARNER: 'enrolment."Created_users"',
}
_ROLE_ORDER = (ROLE_ADMIN, ROLE_STAFF, ROLE_EMPLOYER, ROLE_LEARNER)
#: Subsystems this deployment genuinely has, and the env var(s) that switch each
#: on. Reports whether a name is set — never the value. The alternates mirror the
#: fallbacks the consuming modules themselves accept (e.g. coach_api reads either
#: MICROSOFT_CLIENT_ID or CLIENTID), so this agrees with what actually runs.
_SUBSYSTEMS = [
    ("database", "Enrolment database (Neon)", "Learner, enrolment and auth records", ()),
    ("email", "Azure email", "Invitations and password resets", ()),
    ("blob", "Azure Blob Storage", "Generated compliance documents",
     ("AZURE_STORAGE_CONNECTION_STRING", "AZURE_STORAGE_ACCOUNT")),
    ("graph", "Microsoft Graph", "Teams meetings and Outlook calendar sync",
     ("MICROSOFT_GRAPH_CLIENT_ID", "MICROSOFT_CLIENT_ID", "CLIENTID")),
    ("openai", "AI provider", "Reflection proofreading and transcription",
     ("AZURE_OPENAI_API_KEY", "OPENAI_API_KEY")),
]
