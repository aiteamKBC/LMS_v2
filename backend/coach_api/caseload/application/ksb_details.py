"""KSB progress of one learner: targets, completed codes and the completed-details list shown on the case file."""

from coach_api.caseload.domain.ksb_progress import activity_completion_key
from coach_api.monthly_activity.domain.entries import entry_activity_date
from coach_api.monthly_activity.domain.entries import ksb_evidence_title
from coach_api.monthly_activity.domain.entries import monthly_learning_detail
from coach_api.monthly_activity.domain.entries import monthly_learning_title
from coach_api.monthly_activity.domain.entries import monthly_learning_type
from coach_api.monthly_activity.domain.entries import reported_minutes
from coach_api.monthly_activity.domain.targets import training_plan_component_lookup
from coach_api.shared.domain.dates import format_date
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import list_or_empty
from learner_api.active_users import dedupe_otjh_progress_records
from learner_api.ksb_codes import extract_ksb_codes
from learner_api.ksb_codes import normalize_ksb_parent_code
from learner_api.progress_rules import progress_record_counts_as_achieved
import re


def ksb_sort_key(code: str) -> tuple[int, int, str]:
    normalized = normalize_ksb_parent_code(code)
    match = re.match(r"^([KSB])(\d+)$", normalized)
    if not match:
        return (9, 0, normalized)
    prefix_order = {"K": 0, "S": 1, "B": 2}
    return (prefix_order.get(match.group(1), 9), int(match.group(2)), normalized)


def ksb_type_label(code: str, explicit_type: str = "") -> str:
    value = clean_text(explicit_type).lower()
    if value.startswith("knowledge") or value == "k":
        return "Knowledge"
    if value.startswith("skill") or value == "s":
        return "Skills"
    if value.startswith("behaviour") or value.startswith("behavior") or value == "b":
        return "Behaviours"

    normalized = normalize_ksb_parent_code(code)
    if normalized.startswith("K"):
        return "Knowledge"
    if normalized.startswith("S"):
        return "Skills"
    if normalized.startswith("B"):
        return "Behaviours"
    return clean_text(explicit_type) or "KSB"


def ksb_target_lookup(values) -> dict[str, dict[str, str]]:
    lookup: dict[str, dict[str, str]] = {}
    for value in list_or_empty(values):
        if isinstance(value, str):
            code = normalize_ksb_parent_code(value)
            explicit_type = ""
            description = ""
        elif isinstance(value, dict):
            code = normalize_ksb_parent_code(
                value.get("code") or value.get("Code") or value.get("id") or value.get("number")
            )
            explicit_type = clean_text(value.get("type") or value.get("ksb_type") or value.get("category"))
            description = clean_text(value.get("description") or value.get("label") or value.get("title") or value.get("name"))
        else:
            continue
        if not code:
            continue
        lookup.setdefault(code, {
            "code": code,
            "type": ksb_type_label(code, explicit_type),
            "description": description,
        })
    return lookup


def completed_ksb_codes(progress_entries: list[dict], activity_entries: list[dict]) -> set[str]:
    """KSB codes evidenced by activity the learner actually completed.

    A failed attempt is an attempt, not KSB evidence. Legacy failed quizzes can
    carry an entire profile's codes, which previously made coach totals jump to
    almost 100% while the learner page correctly showed only KSBs evidenced by
    completed activities. The gate is ``learner_api.progress_rules`` — the same
    rule Curriculum impact uses — so it holds for any kind, not just quizzes:
    ``passed=False`` on a Component with real lineage is excluded too.
    """
    completed: set[str] = set()
    for entry in [*progress_entries, *activity_entries]:
        if not isinstance(entry, dict):
            continue
        if not progress_record_counts_as_achieved(entry):
            continue
        completed.update(extract_ksb_codes(entry.get("ksbs")))
    return completed


def apply_canonical_ksb_evidence(payload: dict, metrics: dict | None, aptem_id) -> dict:
    """Merge already-loaded Aptem evidence into the existing browser shape."""
    try:
        if aptem_id is None or int(aptem_id) <= 0 or not metrics:
            return payload
    except (TypeError, ValueError):
        return payload
    sources = metrics.get("_ksb_evidence_sources") or []
    if not sources:
        return payload
    details = payload.setdefault("ksbCompletedDetails", [])
    by_code = {str(item.get("code") or "").upper(): item for item in details if isinstance(item, dict)}
    seen = {(code, str(source.get("id") or "")) for code, item in by_code.items() for source in item.get("sources", [])}
    for source in sources:
        for raw_code in source.get("codes") or []:
            code = normalize_ksb_parent_code(raw_code)
            if not code:
                continue
            detail = by_code.get(code)
            if detail is None:
                detail = {"code": code, "type": ksb_type_label(code), "description": "", "sources": []}
                details.append(detail)
                by_code[code] = detail
            key = (code, str(source.get("id") or ""))
            if key in seen:
                continue
            detail.setdefault("sources", []).append({
                "id": source.get("id"),
                "title": source.get("title") or "Historical activity",
                "typeLabel": source.get("typeLabel") or "Historical activity",
                "source": source.get("source") or "Aptem",
                "activityId": source.get("activityId") or source.get("id"),
                "completedAt": source.get("completedAt"),
                "status": source.get("status"),
                "module": source.get("module"),
                "componentId": source.get("componentId"),
            })
            seen.add(key)
    payload["ksbCompletedDetailCount"] = len(details)
    return payload


def build_ksb_completed_details(
    target_ksbs,
    completed_codes: set[str],
    progress_entries: list[dict],
    activity_entries: list[dict],
    training_plan,
) -> list[dict]:
    target_lookup = ksb_target_lookup(target_ksbs)
    if not target_lookup:
        return []

    completed_in_target = completed_codes & set(target_lookup)
    details_by_code = {
        code: {
            **target_lookup[code],
            "sources": [],
        }
        for code in completed_in_target
    }
    seen_sources_by_code = {code: set() for code in completed_in_target}

    component_lookup = training_plan_component_lookup(training_plan)
    activity_by_quiz: dict[str, dict] = {}
    activity_by_component: dict[str, dict] = {}

    for activity in activity_entries:
        if not isinstance(activity, dict):
            continue
        quiz_id = clean_text(activity.get("quizId"))
        component_id = clean_text(activity.get("componentId"))
        kind = clean_text(activity.get("kind")).lower()
        if quiz_id and quiz_id not in activity_by_quiz:
            activity_by_quiz[quiz_id] = activity
        if component_id:
            keyed_component = f"{kind}:{component_id}" if kind else component_id
            activity_by_component.setdefault(keyed_component, activity)
            activity_by_component.setdefault(component_id, activity)

    source_entries = [
        ("progress", entry)
        for entry in dedupe_otjh_progress_records(progress_entries)
        if isinstance(entry, dict) and progress_record_counts_as_achieved(entry)
    ]
    source_entries.extend(
        ("activity", entry)
        for entry in activity_entries
        if isinstance(entry, dict) and progress_record_counts_as_achieved(entry)
    )

    for index, (source_kind, entry) in enumerate(source_entries):
        entry_codes = extract_ksb_codes(entry.get("ksbs")) & completed_in_target
        if not entry_codes:
            continue

        kind = clean_text(entry.get("kind")).lower()
        quiz_id = clean_text(entry.get("quizId"))
        component_id = clean_text(entry.get("componentId"))
        activity = (
            activity_by_quiz.get(quiz_id)
            if quiz_id
            else activity_by_component.get(f"{kind}:{component_id}") or activity_by_component.get(component_id)
        )
        if source_kind == "activity":
            activity = None

        component_meta = component_lookup.get(component_id, {})
        merged_entry = {
            **(activity or {}),
            **entry,
            "title": ksb_evidence_title(entry, activity, component_meta),
            "module": (
                clean_text(entry.get("moduleTitle") or entry.get("module"))
                or clean_text((activity or {}).get("module"))
                or clean_text(component_meta.get("module"))
            ),
            "week": (
                clean_text(entry.get("weekTitle") or entry.get("week"))
                or clean_text((activity or {}).get("week"))
                or clean_text(component_meta.get("week"))
            ),
        }
        # Declared first, exactly as entry_activity_date orders it: this month's
        # list is filtered by the declared instant, so the date shown beside an
        # entry has to be the same one, or a September list prints October dates.
        recorded_at = (
            clean_text(entry.get("declaredCompletedAt"))
            or clean_text(entry.get("submittedAt"))
            or clean_text((activity or {}).get("at"))
            or clean_text(entry.get("startedAt"))
            or clean_text(entry.get("at"))
        )
        minutes = reported_minutes(entry.get("reportedTime"))
        source_key = activity_completion_key(merged_entry, index)
        source = {
            "id": source_key,
            "title": monthly_learning_title(merged_entry),
            "typeLabel": monthly_learning_type(merged_entry),
            "kind": kind or "activity",
            "componentId": component_id or None,
            "module": clean_text(merged_entry.get("module")) or "--",
            "week": clean_text(merged_entry.get("week")) or "--",
            "reportedTime": clean_text(entry.get("reportedTime")) or "--",
            "hours": round(minutes / 60, 2) if minutes > 0 else None,
            "completedAt": recorded_at or "",
            "completedDate": format_date(recorded_at or entry_activity_date(entry)),
            "detail": monthly_learning_detail(merged_entry),
        }

        for code in entry_codes:
            seen_sources = seen_sources_by_code[code]
            if source_key in seen_sources:
                continue
            seen_sources.add(source_key)
            details_by_code[code]["sources"].append(source)

    details = sorted(details_by_code.values(), key=lambda item: ksb_sort_key(item["code"]))
    for item in details:
        item["sources"].sort(
            key=lambda source: (
                clean_text(source.get("completedAt")),
                clean_text(source.get("title")),
            ),
            reverse=True,
        )
    return details
