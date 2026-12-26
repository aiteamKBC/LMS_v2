"""Write a learner's custom-field answers into their step tables inside the caller's
transaction, clearing answers to questions the layout no longer shows.
"""
from decimal import Decimal, InvalidOperation

from django.db import connections
from enrolment_api.wizard_form.domain.layout_values import (
    COLUMN_RE,
    MAX_TEXT_ANSWER,
    TABLE_RE,
    _q,
    custom_fields,
)
from enrolment_api.wizard_form.infrastructure.layout_store import CONN, current_layout


def _read_path(source, path):
    cur = source
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _is_shown(item, ctx, draft, answers, depth=0):
    """Mirror of the wizard's isShown (layout/resolve.ts) for a custom field."""
    items, item_step, hidden_steps, hidden_builtin = ctx
    if item.get("hidden") or item_step.get(item["key"]) in hidden_steps:
        return False
    cond = item.get("condition")
    if not cond:
        return True
    if depth > 8:
        return False
    trigger = items.get(cond.get("field"))
    if trigger is None:
        if cond.get("field") in hidden_builtin:
            return False
        # A built-in trigger is not in the custom index; read its answer by path.
        path = cond.get("path") or ""
        # The Extended ILR's answers travel apart from the rest of the draft.
        value = _read_path(answers or {}, path[4:]) if path.startswith("ilr.") else _read_path(draft, path)
    else:
        if not _is_shown(trigger, ctx, draft, answers, depth + 1):
            return False
        value = (draft.get("custom") or {}).get(trigger["key"])
    return isinstance(value, str) and value in (cond.get("values") or [])


def _column_value(item, value):
    field_type = item.get("type")
    if field_type == "number":
        text = str(value).strip() if value is not None else ""
        if not text:
            return None
        try:
            number = Decimal(text)
        except InvalidOperation:
            return None
        return number if number.is_finite() else None
    if not isinstance(value, str):
        return None
    text = value.strip()[:MAX_TEXT_ANSWER]
    if not text:
        return None
    if field_type == "dropdown" and text not in (item.get("options") or []):
        return None
    return text


def project_custom_fields(kind, learner_id, draft, answers=None, layout=None):
    """Write the draft's custom answers into their columns, one upsert per table.

    Runs inside the caller's transaction (the Extended ILR save). Only keys the
    draft actually carries are written — an absent key leaves its column alone,
    an explicitly blank one clears it. Removed fields are not written, so their
    stored answers are kept; an answer whose condition is not met is cleared,
    so a question the learner was not shown never keeps a stale answer. Uploads
    are written by their own endpoint, never from the draft.
    """
    custom = (draft or {}).get("custom")
    if not isinstance(custom, dict) or not custom:
        return
    if layout is None:
        layout = current_layout()
    indexed = custom_fields(layout)
    fields = {key: item for key, (item, _slug_) in indexed.items()}
    if not fields:
        return
    steps = (layout or {}).get("steps") or []
    hidden_steps = {s.get("slug") for s in steps if s.get("hidden")}
    hidden_builtin = {
        i.get("key") for s in steps for i in s.get("items") or []
        if i.get("builtin") and (i.get("hidden") or s.get("hidden"))
    }
    ctx = (fields, {key: slug for key, (_item, slug) in indexed.items()}, hidden_steps, hidden_builtin)

    by_table = {}
    for key, value in custom.items():
        item = fields.get(key)
        # Removed fields (and fields on removed steps) keep what they hold.
        if item is None or item.get("hidden") or ctx[1].get(key) in hidden_steps or item.get("type") == "upload":
            continue
        table, column = item.get("table"), item.get("column")
        if not (isinstance(table, str) and TABLE_RE.match(table) and isinstance(column, str) and COLUMN_RE.match(column)):
            continue
        shown = _is_shown(item, ctx, draft, answers)
        by_table.setdefault(table, {})[column] = _column_value(item, value) if shown else None

    with connections[CONN].cursor() as cursor:
        for table, columns in by_table.items():
            names = list(columns)
            quoted = [_q(c, COLUMN_RE) for c in names]
            cursor.execute(
                f'INSERT INTO enrolment.{_q(table, TABLE_RE)} ("Learner_kind", "Learner_id", {", ".join(quoted)}) '
                f"VALUES (%s, %s, {', '.join(['%s'] * len(names))}) "
                'ON CONFLICT ("Learner_kind", "Learner_id") DO UPDATE SET '
                + ", ".join(f"{q} = EXCLUDED.{q}" for q in quoted)
                + ', "Updated_at" = now()',
                [kind, learner_id, *[columns[c] for c in names]],
            )
