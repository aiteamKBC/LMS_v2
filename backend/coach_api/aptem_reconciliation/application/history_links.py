"""Which imported Aptem reviews are proven to belong to a native occurrence by the
learner's own history, never by a matching date alone.
"""
from __future__ import annotations

from collections import defaultdict

from coach_api.aptem_reconciliation.application.reconciliation_codes import (
    FAMILIES,
    _imported_date,
    _iso,
)
from learner_api.review_history import _serialize_review


def _proven_history_links(imported_rows, occurrences, template_family_counts, today):
    """Prove an ordered full-prefix match; never infer identity from one date."""
    links = {}
    by_family = defaultdict(list)
    for source in imported_rows:
        review = _serialize_review(source, {})
        family = FAMILIES.get(str(review.get("type") or "").strip().casefold())
        if family:
            by_family[family].append((source, review))
    for family, rows in by_family.items():
        if template_family_counts.get(family) != 1:
            continue
        expected = sorted(
            (row for row in occurrences if row.get("reviewTypeCode") == family
             and row.get("occurrenceSource", "generated") == "generated"),
            key=lambda row: row["occurrenceNumber"],
        )
        past = [row for row in expected if row["targetDate"] < today]
        completed = sorted(
            ((source, _imported_date(source.get("planned_scheduled_date"), review.get("plannedDate")))
             for source, review in rows if review["status"] == "completed"),
            key=lambda pair: (pair[1] or "", pair[0]["id"]),
        )
        if not past or len(completed) != len(past) or any(
            planned != _iso(occurrence["targetDate"])
            for (_, planned), occurrence in zip(completed, past)
        ):
            continue
        # An open imported review among the historical slots makes the source
        # sequence incomplete even when Completed dates happen to line up.
        if any(review["status"] not in {"completed", "scheduled", "not-scheduled"} or
               review["status"] != "completed" and (
                   not _imported_date(source.get("planned_scheduled_date"), review.get("plannedDate"))
                   or _imported_date(source.get("planned_scheduled_date"), review.get("plannedDate")) < today.isoformat()
               ) for source, review in rows):
            continue
        family_links = {
            source["id"]: (occurrence["reviewTemplateId"], occurrence["occurrenceNumber"])
            for (source, _planned), occurrence in zip(completed, past)
        }
        future = [row for row in expected if row["targetDate"] >= today]
        future_imports = sorted(
            ((source, _imported_date(source.get("planned_scheduled_date"), review.get("plannedDate")))
             for source, review in rows if review["status"] in {"scheduled", "not-scheduled"}),
            key=lambda pair: (pair[1] or "", pair[0]["id"]),
        )
        if len(future_imports) <= len(future) and all(
            planned == _iso(occurrence["targetDate"])
            for (_, planned), occurrence in zip(future_imports, future)
        ):
            family_links.update({
                source["id"]: (occurrence["reviewTemplateId"], occurrence["occurrenceNumber"])
                for (source, _planned), occurrence in zip(future_imports, future)
            })
        links.update(family_links)
    return links
