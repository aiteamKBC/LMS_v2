"""Contract ordering, skill-radar scores, evidence partitions, employment and levy status for the learner profile; no I/O.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
import datetime
import re


def _contract_sort_key(entry):
    value = entry.get("date")
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return str(value or "")


def _skill_radar_codes(value):
    """Return each KSB code once, preserving the Aptem source order."""
    codes = []
    seen = set()
    for match in re.finditer(r"\b([KSB]\d+)\b", str(value or ""), re.IGNORECASE):
        code = match.group(1).upper()
        if code not in seen:
            seen.add(code)
            codes.append(code)
    return codes


_SKILL_RADAR_CATEGORY_RULES = (
    (r"fundamentals of marketing theory|marketing process", "Marketing fundamentals"),
    (r"brand positioning|corporate reputation", "Brand management"),
    (r"customer relationship management|stakeholder management.*customer", "Stakeholder & CRM"),
    (r"business and sector|vision and value", "Business & sector"),
    (r"wider business objectives", "Business objectives"),
    (r"target audience.*decision", "Customer behaviour"),
    (r"legal.*regulatory|compliance frameworks?|data protection", "Legal & compliance"),
    (r"principles of effective market research", "Market research"),
    (r"product development|product/service portfolios?", "Product development"),
    (r"routes? to market|marketing landscape", "Routes to market"),
    (r"communications?\s+channels? and media", "Communication channels"),
    (r"coordinate and maintain.*marketing channels", "Marketing channels"),
    (r"tactical campaigns?|smart objectives?", "Campaign planning"),
    (r"production and distribution.*marketing materials?", "Marketing materials"),
    (r"creative and effective communications?|write and proofread", "Marketing communications"),
    (r"engage and collaborate.*(?:clients?|stakeholders?)|across departments", "Stakeholder collaboration"),
    (r"project and time management", "Project & time management"),
    (r"coordinate several marketing campaigns", "Campaign coordination"),
    (r"liaise with.*stakeholders?|manage.*stakeholders?.*suppliers?", "Stakeholder management"),
    (r"project budgets?|budget", "Budget management"),
    (r"assimilate and analyse data|data and information.*range of sources", "Data analysis"),
    (r"effectiveness of marketing campaigns", "Campaign evaluation"),
    (r"data and research.*derive insights|insights.*future campaigns", "Research insights"),
    (r"business systems? and software", "Business systems"),
    (r"appropriate technologies|web analytics|social media.*crm", "Marketing technology"),
    (r"tenacious and driven|projects? through to completion", "Drive & resilience"),
    (r"self.?starter|adaptable approach|changing work priorities", "Initiative & adaptability"),
    (r"creative and analytical mind|new ways of doing", "Creative thinking"),
    (r"ideas and solutions", "Problem solving"),
    (r"learn from mistakes|improve.*performance", "Continuous improvement"),
    (r"professionalism|reliability and dependability", "Professionalism"),
    (r"collaborative approach|showing empathy", "Collaboration & empathy"),
    (r"ethical behaviour|equality.*diversity", "Ethics & inclusion"),
)


def _skill_radar_text_category(value):
    """Build a concise chart category when Aptem only supplies full KSB text."""
    text = " ".join(str(value or "").split()).strip()
    lowered = text.lower()
    for pattern, category in _SKILL_RADAR_CATEGORY_RULES:
        if re.search(pattern, lowered):
            return category

    concise = re.sub(
        r"^(?:i\s+)?(?:can|understand|know|am able to|have|work with|demonstrate|come up with)\s+",
        "",
        text,
        flags=re.IGNORECASE,
    )
    words = concise.rstrip(" .").split()
    if len(words) > 5:
        concise = " ".join(words[:5])
    return concise[:60].strip().capitalize() or "Competency"


def _skill_radar_score_values(assessed_level, achieved_value, maximum_value):
    """Return the Aptem score using the maximum supplied for this characteristic."""
    try:
        maximum = float(maximum_value)
    except (TypeError, ValueError):
        maximum = 8.0
    if maximum <= 0:
        maximum = 8.0

    try:
        achieved = float(achieved_value)
    except (TypeError, ValueError):
        try:
            achieved = float(assessed_level)
        except (TypeError, ValueError):
            achieved = 0.0

    achieved = max(0.0, min(maximum, achieved))
    return (
        int(achieved) if achieved.is_integer() else achieved,
        int(maximum) if maximum.is_integer() else maximum,
    )


def _skill_radar_snapshot_entries(rows):
    """Normalise the retained KSB snapshot used when a withdrawn Aptem probe is absent."""
    entries = []
    for category, code, title, level in rows:
        score = _skill_radar_level_score(level)
        if score is None:
            continue
        code = str(code or "").strip().upper()
        category_text = str(category or "").strip().lower()
        prefix = code[:1]
        if category_text.startswith("know") or prefix == "K":
            field = "knowledge"
        elif category_text.startswith("behav") or prefix == "B":
            field = "behaviour"
        else:
            field = "skill_score"
        title = str(title or "").strip()
        entries.append({
            "skill": f"{code}: {title}" if code and title else title or code,
            "domain": _skill_radar_text_category(title),
            "ksb_codes": [code] if re.fullmatch(r"[KSB]0*\d+", code) else [],
            "knowledge": score if field == "knowledge" else None,
            "skill_score": score if field == "skill_score" else None,
            "behaviour": score if field == "behaviour" else None,
            # The top of the self-assessment scale (9, Champion).
            "maximum": 9,
        })
    return entries


def _skill_radar_level_score(value):
    text = str(value or "").strip().lower()
    for label, score in (
        ("champion", 9), ("mastery", 8), ("expert", 7), ("proficient", 6),
        ("consistently", 5), ("frequently", 4), ("occasionally", 3),
        ("rarely", 2), ("never", 1),
    ):
        if text.startswith(label):
            return score
    return None


def _skill_radar_entry_sort_key(entry):
    if entry.get("knowledge") is not None:
        dimension = 0
    elif entry.get("skill_score") is not None:
        dimension = 1
    elif entry.get("behaviour") is not None:
        dimension = 2
    else:
        dimension = 3
    first_code = (entry.get("ksb_codes") or [""])[0]
    code_match = re.fullmatch(r"[KSB](\d+)", first_code)
    return (
        dimension,
        int(code_match.group(1)) if code_match else 10**9,
        str(entry.get("domain") or "").lower(),
        str(entry.get("skill") or "").lower(),
    )


def _partition_evidence_items(evidence_items):
    """Keep Aptem's original first evidence fixed; uploads may replace it."""
    archived_items = [
        item for item in evidence_items if item["archived"] and not item["deleted"]
    ]
    source_items = [item for item in evidence_items if not item["uploaded"]]
    original_source_date = min((item["date"] for item in source_items), default=None)
    qualifying_items = [
        item for item in evidence_items
        if not item["archived"]
        and not item["deleted"]
        and (
            item["uploaded"]
            or (original_source_date is not None and item["date"] == original_source_date)
        )
    ]
    first_date = min((item["date"] for item in qualifying_items), default=None)
    first_items = [item for item in qualifying_items if item["date"] == first_date]
    return first_date, first_items, archived_items


def _first_employment_details(value):
    if isinstance(value, dict):
        nested = value.get("employment_details")
        if isinstance(nested, dict) and nested.get("section_found", True):
            return nested
        if value.get("employer_name") and value.get("section_found", True):
            return value
    if isinstance(value, list):
        for item in value:
            details = _first_employment_details(item)
            if details:
                return details
    return None


def _normalise_levy_status(value):
    text = re.sub(r"[\s_-]+", "", str(value or "")).lower()
    if text == "levy":
        return "Levy"
    if text in {"nonlevy", "notlevy"}:
        return "Non-Levy"
    return None
