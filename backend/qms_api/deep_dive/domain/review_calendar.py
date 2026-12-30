"""Overlay the learner calendar's reconciled reviews on the Aptem reporting plan."""
from qms_api.deep_dive.domain.record_fields import _metric_text


def _merge_review_calendar(operational, events):
    """Overlay the learner calendar's reconciled reviews on the reporting plan."""
    merged = dict(operational)
    for group, sources in (("mcm", {"mcr"}), ("pr", {"progress-review"})):
        relevant = [event for event in events if event.get("source") in sources]
        if not relevant:
            continue
        schedule = dict(merged.get(group) or {"last": "", "next": "", "lastCompleted": "", "dates": []})
        dates = [dict(item) for item in schedule.get("dates") or []]
        positions = {item["number"]: index for index, item in enumerate(dates)}
        next_number = max(positions, default=0) + 1
        for event in relevant:
            # Imported rows without an LMS booking already live in the Aptem
            # reporting plan. A linked booking takes precedence in its slot.
            linked = bool(event.get("calendarEventKey"))
            if event.get("reviewSource") == "aptem" and not linked:
                continue
            number = event.get("sequence") or event.get("occurrenceNumber")
            if not isinstance(number, int) or number < 1:
                number = next_number
            date_value = _metric_text(event.get("date") or event.get("scheduledDate") or event.get("targetDate"))
            status_value = _metric_text(event.get("status"))
            if status_value in {"not-scheduled", "scheduled", "in-progress", "awaiting-signature", "completed", "cancelled"}:
                status_value = status_value.replace("-", " ").title()
            if number in positions and linked and event.get("reviewSource") == "aptem":
                old_date = dates[positions[number]]["date"]
                for summary_field in ("last", "next", "lastCompleted"):
                    if old_date and schedule.get(summary_field) == old_date:
                        schedule[summary_field] = date_value
                dates[positions[number]] = {"number": number, "date": date_value, "status": status_value}
            elif number in positions:
                # A separate LMS meeting must not replace an unrelated plan row.
                dates.append({"number": next_number, "date": date_value, "status": status_value})
                next_number += 1
            else:
                dates.append({"number": number, "date": date_value, "status": status_value})
                positions[number] = len(dates) - 1
                next_number = max(next_number, number + 1)
        schedule["dates"] = sorted(dates, key=lambda item: item["number"])
        merged[group] = schedule
    return merged
