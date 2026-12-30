"""Plan tables made ready once per process (never latched while the database is read-only),
and the SQL twin of plan_tables.assignment_name_key.
"""

from manual_audit_api.plan_tables import ensure_plan_tables


# Plan tables are created lazily once per process so a fresh mirror-only
# database never 503s the whole workspace just because the builder was not
# set up yet (setup_manual_audit also creates them).
_TABLES_READY = False


def _ensure_ready(cursor):
    global _TABLES_READY
    if not _TABLES_READY:
        # ensure_plan_tables returns False while Neon has the endpoint
        # read-only (DDL skipped) — don't latch then, or a process that
        # started during a read-only window would never self-heal the tables.
        if ensure_plan_tables(cursor) is not False:
            _TABLES_READY = True


# SQL twin of plan_tables.assignment_name_key — keep the two in sync.
_SLUG_SQL = (
    "coalesce(nullif(btrim(regexp_replace(lower(btrim(coalesce({column}, ''))), "
    "'[^a-z0-9]+', '-', 'g'), '-'), ''), 'unnamed')"
)
