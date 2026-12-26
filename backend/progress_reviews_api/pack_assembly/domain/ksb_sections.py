"""KSB and EPA readiness sections of the pack."""

from __future__ import annotations

from progress_reviews_api.pack_assembly.domain.ksb_progress import (
    build_ksb_progress,
    recorded_ksb_evidence_codes,
)
from progress_reviews_api.pack_assembly.domain.pack_values import NOT_AVAILABLE, _num


def _recommend_evidence(ksb: dict) -> str:
    kind = ksb["type"]
    if kind == "K":
        return f"Add a short written reflection or workplace example that shows applied understanding of {ksb['code']}."
    if kind == "S":
        return f"Capture a live workplace task that demonstrates {ksb['code']} end-to-end, with manager sign-off."
    if kind == "B":
        return f"Record a manager or peer observation evidencing {ksb['code']} in day-to-day practice."
    return f"Agree a specific piece of evidence for {ksb['code']} with the coach."


def _build_ksb_sections(detail: dict, profile, warnings: list) -> dict:
    # Same inputs as the learner page's useKsbProgress: recorded evidence
    # counts, and a KSB that no activity maps to cannot be progressed yet.
    progress = [
        item for item in build_ksb_progress(detail, recorded_ksb_evidence_codes(detail))
        if item["totalCount"] > 0 or item["status"] == "complete"
    ]
    if not progress:
        warnings.append("No KSBs are mapped to this learner's programme activities.")

    def by_type(type_code):
        return [
            {"code": item["code"], "description": item["description"] or NOT_AVAILABLE, "coverage_percentage": item["pct"]}
            for item in progress
            if item["type"] == type_code and item["status"] == "complete"
        ]

    priority = sorted(
        (item for item in progress if item["status"] != "complete"),
        key=lambda item: (item["pct"], item["doneCount"]),
    )[:8]
    priority_out = [
        {
            "code": item["code"],
            "description": item["description"] or NOT_AVAILABLE,
            "coverage_percentage": item["pct"],
            "accepted_count": item["doneCount"],
            "how_to_evidence": _recommend_evidence(item),
            "evidence_to_retain": "Brief, output, manager comment, and a short reflection.",
        }
        for item in priority
    ]

    return {
        "knowledge_evidenced": by_type("K"),
        "skills_evidenced": by_type("S"),
        "behaviours_evidenced": by_type("B"),
        "priority_next": priority_out,
    }, progress


def _build_epa_section(detail: dict, ksb_progress: list, evidence: list, warnings: list) -> dict:
    if ksb_progress:
        overall = round(sum(item["pct"] for item in ksb_progress) / len(ksb_progress))
    else:
        overall = None
        warnings.append("EPA readiness could not be estimated: no KSB coverage data available.")

    quiz_attempts = detail.get("quizAttempts") or []
    if quiz_attempts:
        grades = [_num(a.get("grade"), 0) or 0 for a in quiz_attempts]
        mct_confidence = f"{round(sum(grades) / len(grades))}% average across {len(grades)} quiz attempt(s) to date."
    else:
        mct_confidence = NOT_AVAILABLE
        warnings.append("Multiple Choice Test confidence could not be estimated: no quiz attempts recorded.")

    behaviours = [item for item in ksb_progress if item["type"] == "B"]
    if behaviours:
        pd_pct = round(sum(item["pct"] for item in behaviours) / len(behaviours))
        pd_confidence = f"{pd_pct}% based on Behaviours KSB coverage (not a direct EPA mock result)."
    else:
        pd_confidence = NOT_AVAILABLE

    project_confidence = NOT_AVAILABLE
    warnings.append("Project Showcase confidence has no source data (no mock EPA results are recorded in the LMS).")

    pending = sum(1 for item in evidence if item.get("evidence_status") == "pending")
    rejected = sum(1 for item in evidence if item.get("evidence_status") == "rejected")
    portfolio_risks = []
    if pending:
        portfolio_risks.append(f"{pending} evidence item(s) awaiting review.")
    if rejected:
        portfolio_risks.append(f"{rejected} evidence item(s) rejected and need replacing.")
    if not portfolio_risks:
        portfolio_risks.append("No outstanding portfolio issues identified.")

    admin_risks = []
    low_ksbs = [item for item in ksb_progress if item["status"] != "complete"]
    if low_ksbs:
        admin_risks.append(f"{len(low_ksbs)} KSB(s) below full coverage — see priority KSBs for detail.")
    else:
        admin_risks.append("All assigned KSBs are fully evidenced.")

    return {
        "current_readiness": f"{overall}%" if overall is not None else NOT_AVAILABLE,
        "multiple_choice_test_confidence": mct_confidence,
        "project_showcase_confidence": project_confidence,
        "professional_discussion_confidence": pd_confidence,
        "portfolio_risks": portfolio_risks,
        "evidence_admin_risks": admin_risks,
    }
