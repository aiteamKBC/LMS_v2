"""The append-only enrolment."Wizard_Form_Layouts" table: read the layout in force,
create the layout table, and run the idempotent DDL a published layout needs. Never
drops a column or a table.
"""
import json

from django.db import connections
from enrolment_api.wizard_form.domain.layout_values import (
    COLUMN_RE,
    COLUMN_TYPES,
    INDEX_RE,
    LayoutError,
    TABLE_RE,
    _q,
)


CONN = "enrolment"
LAYOUT_TABLE = "Wizard_Form_Layouts"


def _table_exists(cursor):
    cursor.execute("SELECT to_regclass(%s)", [f'enrolment."{LAYOUT_TABLE}"'])
    return cursor.fetchone()[0] is not None


def read_current(cursor):
    """(version, layout, updated_at, updated_by) of the layout in force, or None."""
    if not _table_exists(cursor):
        return None
    cursor.execute(
        f'SELECT id, "Layout", "Created_at", "Created_by" FROM enrolment."{LAYOUT_TABLE}" '
        "ORDER BY id DESC LIMIT 1"
    )
    row = cursor.fetchone()
    if row is None:
        return None
    layout = row[1]
    if isinstance(layout, str):
        layout = json.loads(layout)
    return row[0], layout, row[2], row[3]


def current_layout():
    """The published layout as a dict, or None when nothing is published."""
    with connections[CONN].cursor() as cursor:
        current = read_current(cursor)
    return current[1] if current else None


def apply_plan(cursor, plan):
    """Create the tables and columns a layout needs. Idempotent; never drops anything."""
    for table, entry in plan.items():
        qt = _q(table, TABLE_RE)
        if entry["create"]:
            cursor.execute(
                f"""CREATE TABLE IF NOT EXISTS enrolment.{qt} (
                    id             bigserial PRIMARY KEY,
                    "Learner_kind" varchar(32) NOT NULL,
                    "Learner_id"   bigint      NOT NULL,
                    "Created_at"   timestamptz NOT NULL DEFAULT now(),
                    "Updated_at"   timestamptz NOT NULL DEFAULT now()
                )"""
            )
        # The projection upserts on (Learner_kind, Learner_id). The built-in
        # tables already carry this index under this name, so it is a no-op there.
        cursor.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_q(entry['index'], INDEX_RE)} "
            f'ON enrolment.{qt} ("Learner_kind", "Learner_id")'
        )
        for column, sql_type in entry["columns"].items():
            if sql_type not in COLUMN_TYPES.values():
                raise LayoutError(f"Refusing column type {sql_type!r}.")
            cursor.execute(f"ALTER TABLE enrolment.{qt} ADD COLUMN IF NOT EXISTS {_q(column, COLUMN_RE)} {sql_type}")


def ensure_layout_table(cursor):
    cursor.execute("CREATE SCHEMA IF NOT EXISTS enrolment")
    cursor.execute(
        f'''CREATE TABLE IF NOT EXISTS enrolment."{LAYOUT_TABLE}" (
            id           bigserial PRIMARY KEY,
            "Layout"     jsonb NOT NULL,
            "Created_by" text,
            "Created_at" timestamptz NOT NULL DEFAULT now()
        )'''
    )
