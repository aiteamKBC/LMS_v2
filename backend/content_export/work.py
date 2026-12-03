"""Authored assessment requirements only; never a source learner's submitted work."""

import ast
import hashlib
import json
from functools import lru_cache
from pathlib import Path

from .contract import ExportError

POLICY_FUNCTIONS = frozenset(
    {
        "text",
        "words",
        "mapping",
        "items",
        "month_bounds",
        "valid_time_entries",
        "coaching_booking_bounds",
        "coaching_booking_windows",
        "presentation_fingerprint",
        "valid_presentation",
        "assignment_checks",
    }
)
POLICY_NODES = {
    "monthly_assignment.py": POLICY_FUNCTIONS,
    "assignment_hours.py": frozenset(
        {"DAILY_LIMIT", "daily_totals", "daily_limit_error"}
    ),
    "booking_calendar.py": frozenset(
        {
            "BookingDateRestriction",
            "ENGLAND_WALES_BANK_HOLIDAYS",
            "COVERED_YEARS",
            "booking_date_restriction",
            "booking_calendar_payload",
        }
    ),
    "assignment_topics.py": frozenset(
        {
            "_RESOURCE_PREFIXES",
            "_TAGS",
            "_has_text",
            "_topic",
            "topic_has_content",
            "definitions",
            "topics_from_settings",
            "topic_id",
        }
    ),
}


@lru_cache(maxsize=1)
def engine():
    parts = []
    for filename, names in sorted(POLICY_NODES.items()):
        tree = ast.parse(
            (Path(__file__).parents[1] / "learner_api" / filename).read_text(
                encoding="utf-8"
            )
        )
        nodes = {}
        for node in tree.body:
            key = getattr(node, "name", None)
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                key = node.targets[0].id
            if key in names:
                nodes[key] = node
        if set(nodes) != names:
            raise ExportError("unknown_work_engine", 503)
        parts.extend(
            filename
            + ":"
            + name
            + ":"
            + ast.dump(nodes[name], include_attributes=False)
            for name in sorted(nodes)
        )
    digest = hashlib.sha256("\n".join(parts).encode()).hexdigest()
    return "apprentice-monthly-v1:" + digest


def ksb_items(conn, module, component):
    raw = component.get("ksb_mappings") or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = []
    items = list(raw) if isinstance(raw, list) else []
    if not items:
        items = list(
            conn.execute(
                """SELECT d.ksb_code AS code FROM curriculum.ksb_component_mappings m
            JOIN curriculum.ksb_standard_definitions d ON d.id=m.standard_ksb_id
            WHERE m.component_id=%s AND m.status='active'
            AND d.ksb_code IS NOT NULL AND d.ksb_code<>'' ORDER BY d.ksb_code LIMIT 1001""",
                [component["id"]],
            )
        )
    # A programme takes its KSBs from its apprenticeship standard, chosen by
    # programme_id alone (never by name).
    chosen = []
    programme_id = module.get("programme_id") or ""
    if programme_id:
        chosen = list(
            conn.execute(
                """SELECT d.ksb_code AS code,d.ksb_description AS description,d.ksb_type AS type
            FROM curriculum.programmes p
            JOIN curriculum.ksb_standard_definitions d
              ON d.standard_ref=p.standard_ref AND d.standard_version=p.standard_version
            WHERE p.programme_id=%s AND d.ksb_code IS NOT NULL AND d.ksb_code<>''
            ORDER BY d.ksb_type,d.ksb_code,d.id LIMIT 1001""",
                [programme_id],
            )
        )
    if not chosen:
        chosen = list(
            conn.execute(
                """SELECT DISTINCT ON (upper(d.ksb_code)) upper(d.ksb_code) AS code,d.ksb_description AS description
            FROM curriculum.ksb_component_mappings m
            JOIN curriculum.ksb_standard_definitions d ON d.id=m.standard_ksb_id
            JOIN curriculum.components c ON c.id=m.component_id
            WHERE c.module_catalogue_id=%s AND m.status='active' AND d.ksb_code IS NOT NULL AND d.ksb_code<>''
            ORDER BY upper(d.ksb_code),CASE m.classification WHEN 'main' THEN 0 WHEN 'secondary' THEN 1 WHEN 'possible' THEN 2 ELSE 3 END,
            m.weight DESC,d.ksb_description LIMIT 1001""",
                [module["id"]],
            )
        )
    if isinstance(chosen, list):
        items.extend(chosen)
    if len(items) > 1000:
        raise ExportError("work_policy_budget_exceeded", 413)
    result = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        code = (
            str(item.get("code") or item.get("ksbCode") or item.get("ksb_code") or "")
            .strip()
            .upper()[:80]
        )
        kind = str(item.get("type") or "").upper()[:1]
        if code and code[:1] not in {"K", "S", "B"} and kind in {"K", "S", "B"}:
            code = kind + code
        if code:
            result[code] = {
                "code": code,
                "title": str(item.get("title") or item.get("name") or code)[:240],
                "description": str(item.get("description") or "")[:4000],
            }
    return list(result.values())


def requirements(conn, module, component, *, authored_settings=None):
    from learner_api.assignment_topics import topics_from_settings
    from learner_api.booking_calendar import booking_calendar_payload

    from .content import canonical_url

    topics = []
    for topic in topics_from_settings(
        authored_settings or component.get("settings") or {}
    ):
        resources = []
        for resource in topic["resources"]:
            uri = canonical_url(resource.get("url"))
            asset = next(
                (a for a in component.get("assets", []) if a["uri"] == uri), None
            )
            if asset:
                resources.append(
                    {
                        "id": asset["id"],
                        "name": str(
                            resource.get("fileName")
                            or resource.get("name")
                            or "Assignment file"
                        )[:255],
                    }
                )
        topics.append(
            {
                key: str(topic.get(key) or "")[:100000]
                for key in ("id", "name", "question", "instructions")
            }
            | {"resources": resources}
        )

    return {
        "engine": engine(),
        "ksbs": ksb_items(conn, module, component),
        "calendar": booking_calendar_payload(),
        "expected_otjh": component.get("expected_otjh") or 0,
        "topics": topics,
        "official_otjh_awarded": False,
    }
