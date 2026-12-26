"""Validate a layout from the builder against the one in force and work out the tables
and columns it needs: cleaned text, conditions and options, custom fields with
server-chosen columns, fields the client dropped restored as hidden, and conditions that
point at real questions.
"""
import secrets

from enrolment_api.wizard_form.domain.layout_values import (
    BUILTIN_KEY_RE,
    BUILTIN_STEP_LABELS,
    BUILTIN_STEP_TABLES,
    COLUMN_RE,
    COLUMN_TYPES,
    CUSTOM_KEY_RE,
    FIELD_TYPES,
    LayoutError,
    MAX_ITEMS_PER_STEP,
    MAX_OPTIONS,
    MAX_STEPS,
    MAX_TEXTS,
    MAX_TEXT_LENGTH,
    PATH_RE,
    TABLE_RE,
    TEXT_KEY_RE,
    _slug,
    custom_fields,
)


def _clean_text(value, field, limit, required=True):
    text = str(value or "").strip()
    if required and not text:
        raise LayoutError(f"{field} is required.")
    if len(text) > limit:
        raise LayoutError(f"{field} must be {limit} characters or fewer.")
    return text


def _clean_condition(raw):
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise LayoutError("A condition must be an object.")
    field = raw.get("field")
    values = raw.get("values")
    if not isinstance(field, str) or not (CUSTOM_KEY_RE.match(field) or BUILTIN_KEY_RE.match(field)):
        raise LayoutError("A condition must name the dropdown it depends on.")
    if not isinstance(values, list) or not values or len(values) > MAX_OPTIONS:
        raise LayoutError("A condition needs at least one answer to show the field for.")
    clean = {"field": field, "values": [_clean_text(v, "A condition answer", 300) for v in values]}
    path = raw.get("path")
    if path:
        if not isinstance(path, str) or not PATH_RE.match(path):
            raise LayoutError("A condition's answer path is not valid.")
        clean["path"] = path
    return clean


def _clean_options(raw):
    if not isinstance(raw, list):
        raise LayoutError("A dropdown needs a list of options.")
    seen, out = set(), []
    for option in raw:
        text = _clean_text(option, "A dropdown option", 300, required=False)
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    if not out:
        raise LayoutError("A dropdown needs at least one option.")
    if len(out) > MAX_OPTIONS:
        raise LayoutError(f"A dropdown can have at most {MAX_OPTIONS} options.")
    return out


def normalize_layout(raw, previous):
    """Validate `raw` against the previous layout and assign storage.

    Returns (layout, plan): the cleaned layout to store, and the DDL it needs as
    {table: {"index": name, "create": bool, "columns": {column: sql_type}}}.
    Raises LayoutError with an admin-facing message.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list):
        raise LayoutError("The layout must have a list of steps.")
    if not raw["steps"]:
        raise LayoutError("The wizard needs at least one step.")
    if len(raw["steps"]) > MAX_STEPS:
        raise LayoutError(f"The wizard can have at most {MAX_STEPS} steps.")

    prev_fields = custom_fields(previous)
    prev_steps = {
        s.get("slug"): s for s in (previous or {}).get("steps") or [] if isinstance(s, dict) and not s.get("builtin")
    }
    used_tables = {t for t, _i, _c in BUILTIN_STEP_TABLES.values()}
    used_tables.update(s.get("table") for s in prev_steps.values() if s.get("table"))
    used_columns = {(f.get("table"), f.get("column")) for f, _s in prev_fields.values()}
    used_keys = set(prev_fields)

    steps, step_tables, seen_slugs, seen_keys = [], {}, set(), set()
    # The builder gives a new field a temporary key; the server assigns the real
    # one. A condition in the same publish may point at the temporary key.
    renamed = {}

    for raw_step in raw["steps"]:
        if not isinstance(raw_step, dict):
            raise LayoutError("Each step must be an object.")
        slug = raw_step.get("slug")
        builtin = slug in BUILTIN_STEP_TABLES
        label = _clean_text(raw_step.get("label") or BUILTIN_STEP_LABELS.get(slug), "A step name", 120)
        if builtin:
            table, index, create = BUILTIN_STEP_TABLES[slug]
        else:
            # A step keeps the slug it was first published with; a new one gets
            # a fresh slug from the server, whatever the client called it.
            if slug not in prev_steps or slug in seen_slugs:
                slug = f"custom-{_slug(label, 30).replace('_', '-')}-{secrets.token_hex(2)}"
            prior = prev_steps.get(slug)
            table = prior.get("table") if prior else None
            if not table or not TABLE_RE.match(table):
                base = f"Wizard_Custom_{_slug(label, 40)}"
                table, n = base, 2
                while table in used_tables:
                    table, n = f"{base}_{n}", n + 1
                used_tables.add(table)
            index, create = f"{table.lower()}_learner_uniq"[:63], True
        if slug in seen_slugs:
            raise LayoutError(f"The step '{label}' appears twice.")
        seen_slugs.add(slug)
        step_tables[slug] = (table, index, create)

        raw_items = raw_step.get("items") or []
        if not isinstance(raw_items, list) or len(raw_items) > MAX_ITEMS_PER_STEP:
            raise LayoutError(f"'{label}' has too many items.")
        items = []
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                raise LayoutError("Each item must be an object.")
            if raw_item.get("builtin"):
                key = raw_item.get("key")
                if not isinstance(key, str) or not BUILTIN_KEY_RE.match(key) or key.startswith("cf_"):
                    raise LayoutError("A built-in item has an invalid key.")
                item = {"key": key, "builtin": True, "hidden": bool(raw_item.get("hidden"))}
                if isinstance(raw_item.get("required"), bool):
                    item["required"] = raw_item["required"]
                condition = _clean_condition(raw_item.get("condition"))
                if condition:
                    item["condition"] = condition
            else:
                item = _normalize_custom(raw_item, slug, table, label, prev_fields, used_keys, used_columns)
                key = item["key"]
                if raw_item.get("key") and raw_item.get("key") != key:
                    renamed[raw_item["key"]] = key
            if key in seen_keys:
                raise LayoutError(f"An item appears twice in the wizard ({key}).")
            seen_keys.add(key)
            items.append(item)

        step = {"slug": slug, "label": label, "builtin": builtin, "hidden": bool(raw_step.get("hidden")), "items": items}
        if not builtin:
            step["table"] = table
        steps.append(step)

    _restore_missing(steps, step_tables, prev_steps, prev_fields, seen_keys)
    for s_ in steps:
        for i_ in s_["items"]:
            if i_.get("condition") and i_["condition"]["field"] in renamed:
                i_["condition"]["field"] = renamed[i_["condition"]["field"]]
    _check_conditions(steps)

    texts = _clean_texts(raw.get("texts"))

    plan = {}
    for step in steps:
        for item in step["items"]:
            if item.get("builtin"):
                continue
            table = item["table"]
            index, create = _table_meta(table, step_tables)
            entry = plan.setdefault(table, {"index": index, "create": create, "columns": {}})
            entry["columns"][item["column"]] = COLUMN_TYPES[item["type"]]
    layout = {"steps": steps}
    if texts:
        layout["texts"] = texts
    return layout, plan


def _clean_texts(raw):
    """The builder's edited wording, by text slot. Blank edits are dropped (the
    standard wording applies); which slots exist is the frontend registry's
    business, so only the shape is checked here."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise LayoutError("Edited wording must be an object.")
    if len(raw) > MAX_TEXTS:
        raise LayoutError("Too many edited texts.")
    out = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not TEXT_KEY_RE.match(key):
            raise LayoutError("Edited wording has an invalid key.")
        if not isinstance(value, str):
            raise LayoutError("Edited wording must be text.")
        if len(value) > MAX_TEXT_LENGTH:
            raise LayoutError(f"Edited wording must be {MAX_TEXT_LENGTH:,} characters or fewer.")
        if value.strip():
            out[key] = value
    return out


def _table_meta(table, step_tables):
    for t, index, create in list(step_tables.values()) + list(BUILTIN_STEP_TABLES.values()):
        if t == table:
            return index, create
    return f"{table.lower()}_learner_uniq"[:63], True


def _normalize_custom(raw_item, step_slug, step_table, step_label, prev_fields, used_keys, used_columns):
    key = raw_item.get("key")
    prior = prev_fields.get(key)[0] if key in prev_fields else None
    label = _clean_text(raw_item.get("label"), f"A field on '{step_label}' needs a label;", 300)
    field_type = raw_item.get("type")
    if field_type not in FIELD_TYPES:
        raise LayoutError(f"'{label}' needs a type: text, number, upload or dropdown.")

    if prior:
        # Storage is fixed once assigned; so is the type, since it decides the
        # column's SQL type and the answers already stored in it.
        if field_type != prior.get("type"):
            raise LayoutError(
                f"'{label}' was published as a {prior.get('type')} field; its type cannot change. "
                "Remove it and add a new field instead."
            )
        table, column = prior.get("table"), prior.get("column")
    else:
        stem = _slug(label)
        key, n = f"cf_{stem}", 2
        while key in used_keys:
            key, n = f"cf_{stem}_{n}", n + 1
        used_keys.add(key)
        table = step_table
        column, n = f"Custom_{key[3:]}", 2
        while (table, column) in used_columns:
            column, n = f"Custom_{key[3:]}_{n}", n + 1
        used_columns.add((table, column))

    if not (isinstance(table, str) and TABLE_RE.match(table)) or not (isinstance(column, str) and COLUMN_RE.match(column)):
        raise LayoutError(f"'{label}' has invalid storage.")

    item = {
        "key": key,
        "builtin": False,
        "hidden": bool(raw_item.get("hidden")),
        "required": bool(raw_item.get("required")),
        "label": label,
        "type": field_type,
        "table": table,
        "column": column,
    }
    help_text = _clean_text(raw_item.get("helpText"), "Help text", 500, required=False)
    if help_text:
        item["helpText"] = help_text
    if field_type == "dropdown":
        item["options"] = _clean_options(raw_item.get("options"))
    condition = _clean_condition(raw_item.get("condition"))
    if condition:
        item["condition"] = condition
    return item


def _restore_missing(steps, step_tables, prev_steps, prev_fields, seen_keys):
    """Put back, hidden, any custom step or field the new layout leaves out.

    A field once published owns a column holding learners' answers; dropping it
    from the layout would orphan that column, so it is kept as removed instead.
    """
    by_slug = {s["slug"]: s for s in steps}
    for slug, prior in prev_steps.items():
        if slug not in by_slug and isinstance(prior.get("table"), str) and TABLE_RE.match(prior["table"]):
            step = {"slug": slug, "label": prior.get("label") or slug, "builtin": False, "hidden": True,
                    "items": [], "table": prior["table"]}
            steps.append(step)
            by_slug[slug] = step
            step_tables[slug] = (prior["table"], f"{prior['table'].lower()}_learner_uniq"[:63], True)
    for key, (prior, slug) in prev_fields.items():
        if key in seen_keys:
            continue
        home = by_slug.get(slug) or steps[0]
        home["items"].append({**prior, "hidden": True})
        seen_keys.add(key)


def _check_conditions(steps):
    items = {i["key"]: i for s in steps for i in s["items"]}
    for item in items.values():
        cond = item.get("condition")
        if not cond:
            continue
        trigger = items.get(cond["field"])
        label = item.get("label") or item["key"]
        if trigger is None:
            raise LayoutError(f"'{label}' depends on a field that is not in the wizard.")
        if trigger is item:
            raise LayoutError(f"'{label}' cannot depend on itself.")
        if not trigger.get("builtin"):
            if trigger.get("type") != "dropdown":
                raise LayoutError(f"'{label}' can only depend on a dropdown field.")
            unknown = [v for v in cond["values"] if v not in trigger.get("options", [])]
            if unknown:
                raise LayoutError(f"'{label}' depends on answers the dropdown does not offer: {', '.join(unknown)}.")
            cond.pop("path", None)
        elif not cond.get("path"):
            raise LayoutError(f"'{label}' depends on a built-in question without saying where its answer is.")
