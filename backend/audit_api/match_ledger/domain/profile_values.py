"""Evidence partitions, employer and CV terms, skill-radar scores and levy status for the learner profile; no I/O.

Moved from audit_api/learner_match_ledger_views.py unchanged.
"""
import json
import re

from audit_api.match_ledger.domain.value_parsing import _iso_date, _to_float


def _partition_evidence_items(evidence_items):
    """Keep Aptem's original first evidence fixed; uploads may replace it.

    Archiving the original source evidence must not promote Aptem's second
    evidence. An auditor-uploaded item is the only replacement candidate.
    """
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
            (
                item["uploaded"]
                and item.get("component_name") not in {
                    "Break in learning evidence",
                    "Last date of learning evidence",
                    "Return to learning evidence",
                }
            )
            or (original_source_date is not None and item["date"] == original_source_date)
        )
    ]
    first_date = min((item["date"] for item in qualifying_items), default=None)
    first_items = [item for item in qualifying_items if item["date"] == first_date]
    return first_date, first_items, archived_items


def _break_evidence_items(evidence_items, evidence_date):
    """Return active evidence recorded on one significant break date."""
    target_date = _iso_date(evidence_date)
    if target_date is None:
        return []
    return [
        item for item in evidence_items
        if not item["archived"]
        and not item["deleted"]
        and _iso_date(item["date"]) == target_date
    ]


def _last_learning_evidence_items(evidence_items, last_learning_date):
    """Use same-day evidence, falling back to the latest earlier learning day."""
    target_date = _iso_date(last_learning_date)
    if target_date is None:
        return []
    dated_items = [
        item for item in evidence_items
        if _iso_date(item["date"]) is not None
        and _iso_date(item["date"]) <= target_date
    ]
    matching_date = max(
        (_iso_date(item["date"]) for item in dated_items),
        default=None,
    )
    if matching_date is None:
        return []
    return [
        item for item in dated_items
        if _iso_date(item["date"]) == matching_date
        and not item["archived"]
        and not item["deleted"]
    ]


def _employer_details_from_contract_profile(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, dict):
        return None

    employer = value.get("employer")
    if not isinstance(employer, dict):
        employer = {}
    raw = value.get("raw")
    if not isinstance(raw, dict):
        raw = {}
    manager = employer.get("manager")
    if not isinstance(manager, dict):
        manager = {}
    address = employer.get("address")
    if not isinstance(address, dict):
        address = {}

    employer_name = employer.get("name") or raw.get("UserEmployer_Organization")
    job_title = employer.get("job_title") or raw.get("UserILRSummary_JobTitle")
    workplace_address = address.get("formatted") or raw.get("UserEmployer_Address")
    manager_name = manager.get("name") or raw.get("UserEmployer_ManagerName")
    manager_email = manager.get("email") or raw.get("UserEmployer_ManagerEmail")
    manager_phone = manager.get("phone_number") or raw.get("UserEmployer_ManagerPhone")
    if not any((employer_name, job_title, workplace_address, manager_name, manager_email, manager_phone)):
        return None
    return {
        "employer_name": employer_name or None,
        "job_title": job_title or None,
        "workplace_address": workplace_address or None,
        "employment_start_date": None,
        "contracted_hours_per_week": None,
        "employment_type": None,
        "working_pattern": None,
        "line_manager": {
            "name": manager_name or None,
            "email": manager_email or None,
            "phone": manager_phone or None,
            "job_title": None,
        },
    }


def _cv_employment_terms(value):
    """Read the two contract terms that only exist in the extracted CV data."""
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            return None
        if decoded == value:
            return None
        return _cv_employment_terms(decoded)

    if isinstance(value, list):
        for item in value:
            terms = _cv_employment_terms(item)
            if terms:
                return terms
        return None

    if not isinstance(value, dict):
        return None

    if value.get("section_found", True):
        employer_name = _cv_optional_text(value.get("employer_name"))
        start_date = _cv_optional_text(value.get("employment_start_date"))
        contracted_hours = _to_float(value.get("contracted_hours_per_week"))
        if start_date is not None or contracted_hours is not None:
            return {
                "employer_name": employer_name,
                "employment_start_date": start_date,
                "contracted_hours_per_week": contracted_hours,
            }

    for nested in value.values():
        terms = _cv_employment_terms(nested)
        if terms:
            return terms
    return None


def _cv_optional_text(value):
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in {"", "none", "null", "n/a", "-"}:
        return None
    return text


def _skill_radar_characteristic(value):
    text = str(value or "").strip() or "Skill"
    labelled_match = re.match(
        r"Understanding of (.+?) \((Knowledge|Skill|Behaviour)\)",
        text,
        re.IGNORECASE,
    )
    if labelled_match:
        score_type = labelled_match.group(2).lower()
        field = {
            "knowledge": "knowledge",
            "skill": "skill_score",
            "behaviour": "behaviour",
        }[score_type]
        return labelled_match.group(1).strip(), field

    code_match = re.search(r"(?:^|[\s(:.\-])([KSB])\d+\b", text, re.IGNORECASE)
    prefix = code_match.group(1).upper() if code_match else "S"
    field = {
        "K": "knowledge",
        "S": "skill_score",
        "B": "behaviour",
    }[prefix]
    # A number of Aptem standards use ``K01 Description`` rather than
    # ``K01: Description``. Treat both forms identically so the full KSB text
    # never becomes the chart's category label.
    direct_code = re.match(
        r"\s*[KSB]0*\d+\s*(?::|[.\-])?\s+(.+)",
        text,
        re.IGNORECASE,
    )
    return (_skill_radar_text_category(direct_code.group(1)) if direct_code else text), field


_SKILL_RADAR_CATEGORY_RULES = (
    (r"works flexibly|adapts? to circumstances", "Adaptability"),
    (r"works collaboratively|builds strong relationships", "Collaboration"),
    (r"accountability and ownership|ownership of (?:their|the) tasks", "Accountability"),
    (r"operates professionally|integrity and confidentiality", "Professionalism"),
    (r"learning opportunities|continuous professional development", "Continuous development"),
    (r"differences between projects and business as usual|alignment between the project and organisational objectives|interdependencies between project, programme|project context|project governance structure|functional, matrix and project structures|roles and responsibilities within a project|life cycle approaches|business case|project management plan", "Project context & governance"),
    (r"define,? record,? integrate,? deliver,? and manage scope|configuration management and change control|change control processes?|management of project scope", "Scope & change"),
    (r"stakeholders?|communication techniques|managing conflict|working collaboratively|influence and negotiate|resolve conflict|adapt communications?|project vision", "Stakeholders & communication"),
    (r"information management|technology and software|digital tools?|presentation tools", "Information & technology"),
    (r"estimating methods?|earned value|project scheduling|schedule activities|integrated schedules|allocation and management of resources|project budgets?|resource management|manages resources|resources through the project|critical path|approved project budget", "Planning, cost & resources"),
    (r"project risk and issue|risk management plan|project risks? and issues?|mitigate risks?", "Risk & issues"),
    (r"procurement strategies|quality requirements|quality management plan|quality control", "Procurement & quality"),
    (r"evaluating project success|lessons learned|continual improvement", "Evaluation & improvement"),
    (r"regulations? and legislation|relevant legislation|sustainability|net carbon|ethical and inclusive|codes? of practice|ethical guidance", "Compliance & sustainability"),
    (r"monitoring and reporting|track,? interpret and report|collate and analyse information|use data to inform|underpinning data", "Monitoring & reporting"),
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


def _skill_radar_codes(value):
    """Return each KSB code once, in the order Aptem supplied it."""
    codes = []
    seen = set()
    for match in re.finditer(r"\b([KSB]\d+)\b", str(value or ""), re.IGNORECASE):
        code = match.group(1).upper()
        if code not in seen:
            seen.add(code)
            codes.append(code)
    return codes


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
    fields = {
        "knowledge": 0 if entry.get("knowledge") is not None else None,
        "skill_score": 1 if entry.get("skill_score") is not None else None,
        "behaviour": 2 if entry.get("behaviour") is not None else None,
    }
    dimension = next((value for value in fields.values() if value is not None), 3)
    first_code = (entry.get("ksb_codes") or [""])[0]
    code_match = re.fullmatch(r"[KSB](\d+)", first_code)
    return (
        dimension,
        int(code_match.group(1)) if code_match else 10**9,
        str(entry.get("domain") or "").lower(),
        str(entry.get("skill") or "").lower(),
    )


def _normalise_levy_status(value):
    text = re.sub(r"[\s_-]+", "", str(value or "")).lower()
    if text == "levy":
        return "Levy"
    if text in {"nonlevy", "notlevy"}:
        return "Non-Levy"
    return None


def _skill_radar_sort_key(value):
    text = str(value or "")
    code_match = re.search(r"(?:^|[\s(:.\-])([KSB])(\d+)\b", text, re.IGNORECASE)
    if not code_match:
        return (3, 0, text.lower())
    prefix_order = {"K": 0, "S": 1, "B": 2}
    return (prefix_order[code_match.group(1).upper()], int(code_match.group(2)), text.lower())


def _normalise_employer_name(value):
    text = _cv_optional_text(value)
    if text is None:
        return None
    words = re.findall(r"[a-z0-9]+", text.lower().replace("&", " and "))
    suffixes = {"limited", "ltd"}
    while words and words[-1] in suffixes:
        words.pop()
    return " ".join(words) or None


def _merge_matching_cv_employment_terms(employment, candidates):
    if not isinstance(employment, dict):
        return employment
    employer_name = employment.get("employer_name")
    matching_terms = next(
        (
            candidate
            for candidate in candidates
            if _normalise_employer_name(candidate.get("employer_name"))
            == _normalise_employer_name(employer_name)
            and _normalise_employer_name(employer_name) is not None
        ),
        None,
    )
    if matching_terms is None:
        return employment
    if employment.get("employment_start_date") is None:
        employment["employment_start_date"] = matching_terms.get("employment_start_date")
    if employment.get("contracted_hours_per_week") is None:
        employment["contracted_hours_per_week"] = matching_terms.get("contracted_hours_per_week")
    return employment
