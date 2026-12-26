"""KSB progress: Python port of the learner journey's KSB coverage rules."""

from __future__ import annotations

from learner_api.progress_rules import progress_record_counts_as_completed
from progress_reviews_api.pack_assembly.domain.pack_values import _clean, _num


def ksb_parent_code(code) -> str:
    return _clean(code).upper().split(".")[0]


def ksb_type_code(kind, code="") -> str:
    value = _clean(kind).upper() or _clean(code)[:1].upper()
    if value == "K" or value.startswith("KNOWLEDGE"):
        return "K"
    if value == "S" or value.startswith("SKILL"):
        return "S"
    if value == "B" or value.startswith("BEHAVIOUR") or value.startswith("BEHAVIOR"):
        return "B"
    return "?"


def progress_counts_as_achieved(record: dict) -> bool:
    """The shared learner-view rule; see learner_api.progress_rules."""
    return progress_record_counts_as_completed(record)


def completed_component_ids(detail: dict) -> set:
    """Mirrors frontend/src/utils/learnerJourney.ts::completedComponentIds."""
    ids = set()
    for row in detail.get("videoProgress") or []:
        cid = row.get("componentId")
        if cid and progress_counts_as_achieved(row):
            ids.add(cid)
    for row in detail.get("componentProgress") or []:
        cid = row.get("componentId")
        if cid and progress_counts_as_achieved(row):
            ids.add(cid)
    return ids


def recorded_ksb_evidence_codes(detail: dict) -> set:
    """Mirrors frontend/src/utils/learnerJourney.ts::recordedKsbEvidenceCodes."""
    records = [
        *[a for a in detail.get("quizAttempts") or [] if progress_counts_as_achieved({**a, "kind": "quiz"})],
        *[r for r in detail.get("videoProgress") or [] if progress_counts_as_achieved(r)],
        *[r for r in detail.get("componentProgress") or [] if progress_counts_as_achieved(r)],
    ]
    return {ksb_parent_code(code) for record in records for code in record.get("ksbs") or [] if ksb_parent_code(code)}


def build_ksb_progress(detail: dict, evidenced_codes=None) -> list:
    """Python port of frontend/src/utils/learnerJourney.ts::buildKsbProgress.

    KSB coverage reflects the whole programme to date, not just the review
    window — matching how the existing client-side deck (page.tsx) computes
    it, since a KSB earned two reviews ago is still earned.
    """
    done = completed_component_ids(detail)
    evidenced = {ksb_parent_code(code) for code in (evidenced_codes or [])}
    by_code: dict[str, list] = {}

    for component in detail.get("components") or []:
        component_id = component.get("componentId") or ""
        if not component_id:
            continue
        for mapping in component.get("ksbMappings") or []:
            code = ksb_parent_code(mapping.get("code"))
            if not code:
                continue
            by_code.setdefault(code, []).append({
                "componentId": component_id,
                "title": component.get("component") or "Activity",
                "module": component.get("module"),
                "week": component.get("week"),
                "type": component.get("type"),
                "weight": _num(mapping.get("weight"), 0) or 0,
                "classification": mapping.get("classification"),
                "done": component_id in done,
            })

    results = []
    for ksb in detail.get("ksbs") or []:
        code = _clean(ksb.get("code")).upper()
        contributors = sorted(
            by_code.get(code, []),
            key=lambda c: (c["done"], -c["weight"]),
        )
        available_weight = sum(c["weight"] for c in contributors)
        recorded_evidence = code in evidenced
        earned_weight = available_weight if recorded_evidence else sum(
            c["weight"] for c in contributors if c["done"]
        )
        done_count = sum(1 for c in contributors if c["done"])
        if recorded_evidence:
            pct = 100
        elif available_weight > 0:
            pct = max(0, min(100, round(earned_weight / available_weight * 100)))
        else:
            pct = 0
        if recorded_evidence or (available_weight > 0 and earned_weight >= available_weight):
            status = "complete"
        elif earned_weight > 0:
            status = "in-progress"
        else:
            status = "not-started"
        results.append({
            "code": code,
            "type": ksb_type_code(ksb.get("type"), code),
            "description": ksb.get("description") or "",
            "availableWeight": available_weight,
            "earnedWeight": earned_weight,
            "pct": pct,
            "status": status,
            "contributors": contributors,
            "doneCount": done_count,
            "totalCount": len(contributors),
        })
    return results
