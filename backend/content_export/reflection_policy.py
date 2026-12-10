"""Read-only reflection contract matching ReflectionWindow's seven checks.

The form in frontend/src/components/feature/ReflectionWindow.tsx is the source
for the 100-word learning, selected KSB ratings, application, consent, benefit,
time confirmation and declaration requirements. No learner data is read here.
"""

import ast
import hashlib
import math
from datetime import date
from functools import lru_cache
from pathlib import Path

FORM_READINESS_SHA256 = (
    "728382bf219bfab03ccd73513c85697d8b4460f9f483a667894f7d23c2fc63f7"
)

BENEFITS = (
    "Improved productivity",
    "Better customer service",
    "Better marketing performance",
    "Better project planning or control",
    "Improved communication",
    "Better data use",
    "Reduced errors",
    "Better compliance",
    "Cost saving",
    "Improved quality",
    "Improved teamwork",
    "Stronger innovation",
)


def text(value):
    return value.strip() if isinstance(value, str) else ""


def number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def reflection_checks(payload, *, allowed_ksbs, files, evidence_required=False):
    claims = payload.get("claims") or []
    codes = [claim.get("code") for claim in claims if isinstance(claim, dict)]
    ksbs = (
        len(codes) == len(claims)
        and len(codes) == len(set(codes))
        and (bool(codes) or not allowed_ksbs)
        and all(
            claim.get("code") in allowed_ksbs
            and text(claim.get("explanation"))
            and all(
                number(claim.get(key)) and 1 <= claim[key] <= 5
                for key in ("before", "after")
            )
            for claim in claims
        )
    )
    evidence = payload.get("evidence") or []
    evidence_ok = (
        len(evidence) == len(set(evidence))
        and all(identity in files for identity in evidence)
        and (not evidence_required or bool(evidence))
        and (not evidence or payload.get("evidenceConsent") is True)
    )
    try:
        date.fromisoformat(payload.get("dateCompleted") or "")
        valid_date = True
    except (TypeError, ValueError):
        valid_date = False
    hours = payload.get("actualTimeHours")
    values = (
        (
            "learning",
            "Learning reflection: at least 100 words",
            len(text(payload.get("learningReflection")).split()) >= 100,
        ),
        (
            "ksbs",
            "Selected programme KSBs explained and rated before and after",
            bool(ksbs),
        ),
        (
            "application",
            "Workplace application or support request",
            payload.get("applicationType") in {"already", "plan", "unsure"}
            and bool(text(payload.get("applicationText"))),
        ),
        (
            "evidence",
            "Owned evidence and permission to share with the reviewer",
            bool(evidence_ok),
        ),
        (
            "benefit",
            "Employer benefit selected and explained",
            bool(payload.get("selectedBenefits"))
            and all(item in BENEFITS for item in payload["selectedBenefits"])
            and bool(text(payload.get("benefitExplanation"))),
        ),
        (
            "time",
            "Learning date, time and OTJH confirmation",
            number(hours)
            and hours >= 0
            and valid_date
            and payload.get("paidHours") in {"yes", "no"}
            and payload.get("otjhConfirmed") is True,
        ),
        (
            "declaration",
            "Signed learner declaration",
            payload.get("signedDeclaration") is True,
        ),
    )
    return [
        {"key": key, "label": label, "passed": bool(passed)}
        for key, label, passed in values
    ]


@lru_cache(maxsize=1)
def engine():
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    names = {"FORM_READINESS_SHA256", "BENEFITS", "text", "number", "reflection_checks"}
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
        from .contract import ExportError

        raise ExportError("unknown_reflection_engine", 503)
    digest = hashlib.sha256(
        "\n".join(
            name + ":" + ast.dump(nodes[name], include_attributes=False)
            for name in sorted(nodes)
        ).encode()
    ).hexdigest()
    return "apprentice-reflection-v1:" + digest


def requirements(conn, module, component):
    from learner_api.booking_calendar import booking_calendar_payload

    from .work import ksb_items

    return {
        "engine": engine(),
        "ksbs": ksb_items(conn, module, component),
        "benefits": list(BENEFITS),
        "calendar": booking_calendar_payload(),
        "expected_otjh": component.get("expected_otjh") or 0,
        "evidence_required": bool(component.get("workplace_evidence_required")),
        "official_otjh_awarded": False,
    }
