"""The activity's own KSB mappings, the programme's KSB framework and its apprenticeship standard."""
import logging

from coach_api.ai_feedback.domain.draft_values import _decode_json, _s
from django.db import DatabaseError, connections
from learner_api.ksb_sources import resolve_source

logger = logging.getLogger('coach_api.ai_marking')


def _programme_links(programme_name, programme_id=None):
    """The programme ids and KSB profile references behind a programme name.

    The marking queue stores a display name ("MBA"), while KSB profiles are
    keyed on programme *ids* ("PROG-2026..."), so the name has to be resolved
    through curriculum.programmes first. A name can map to several rows -- the
    same programme rebuilt for a new cohort -- so every match is returned.
    """
    try:
        with connections["default"].cursor() as cur:
            cur.execute(
                """
                SELECT programme_id, CASE WHEN standard_ref IS NOT NULL AND standard_version IS NOT NULL
                    THEN 'standard:' || lower(standard_ref) || '-v' || replace(standard_version,'.','-') ELSE '' END
                  FROM curriculum.programmes
                 WHERE (%s<>'' AND programme_id=%s) OR (%s='' AND lower(btrim(name))=%s)
                """,
                [_s(programme_id), _s(programme_id), _s(programme_id), _s(programme_name).lower()],
            )
            rows = cur.fetchall()
    except DatabaseError:
        logger.warning("Could not resolve programme %s", programme_name, exc_info=True)
        return [], []

    if len(rows) != 1:
        return [], []
    ids = [_s(row[0]) for row in rows if _s(row[0])]
    sources = [_s(row[1]) for row in rows if _s(row[1])]
    return ids, sources


def load_component_ksbs(activity_id):
    from curriculum_api.canonical_read_sql import component_ksb_mappings_sql
    """The KSBs assigned to this component, as the curriculum author set them.

    This is the framework the model is allowed to map against. Handing over the
    whole programme profile instead -- 71 codes for a single reading task --
    invites the model to claim KSBs the activity was never designed to evidence,
    and a coach reading a plausible mapping has no easy way to tell that the
    activity does not carry that KSB at all.

    Returns ``(text, count)``. A count of zero is meaningful and must not be
    quietly replaced with the programme list: it says the component has no KSBs
    assigned yet, which is a fact about the curriculum the coach should see.
    """
    try:
        with connections["default"].cursor() as cur:
            cur.execute(
                f"SELECT c.title, {component_ksb_mappings_sql('c')} FROM curriculum.components c WHERE c.id = %s",
                [_s(activity_id)],
            )
            row = cur.fetchone()
    except DatabaseError:
        logger.warning("Could not load component KSBs for %s", activity_id, exc_info=True)
        return "", 0

    if not row:
        return "", 0

    title, mappings = row
    mappings = _decode_json(mappings) or []
    if not isinstance(mappings, list):
        return "", 0

    lines = []
    for item in mappings:
        if not isinstance(item, dict):
            continue
        code = _s(item.get("ksb_code") or item.get("code"))
        description = _s(item.get("description"))
        if not code:
            continue
        # Classification and weight are carried through because the author used
        # them to say which KSBs this activity mainly evidences and which it
        # only touches -- a distinction the feedback should respect.
        qualifiers = []
        classification = _s(item.get("classification"))
        weight_class = _s(item.get("weight_class") or item.get("weightClass"))
        if classification:
            qualifiers.append(classification)
        if weight_class:
            qualifiers.append(f"{weight_class} weighting")
        suffix = f" [{', '.join(qualifiers)}]" if qualifiers else ""
        lines.append(f"{code}: {description}{suffix}" if description else f"{code}{suffix}")

    if not lines:
        return "", 0

    header = f"KSBs assigned to this activity ({_s(title)})"
    return f"{header}\n\n" + "\n".join(lines), len(lines)


def load_ksb_framework(programme_name, programme_id=None):
    """Resolve the official standard by programme identity, or an unambiguous name.

    Historical answers retain their snapshots; removed manual profile selectors
    never supply official assessment definitions.
    """
    linked_ids, linked_sources = _programme_links(programme_name, programme_id)
    for source in linked_sources:
        resolved = resolve_source(source, using="default")
        applied = [
            f"{item['code']}: {item['description']}"
            for item in resolved.items if item["code"] and item["description"]
        ]
        if applied:
            heading = (
                f"Apprenticeship standard: {resolved.label} ({resolved.source_id})"
                if resolved.kind == "standard" else f"KSB profile: {resolved.label}"
            )
            return f"{heading}\n\n" + "\n".join(applied), len(applied)

    return "", 0


def _programme_standard(programme_name):
    """The apprenticeship standard reference behind a programme, e.g. "st0845".

    Read from the KSB profile the programme resolves to, so the EPA plan is
    chosen by the same link that chose the KSBs rather than by a second,
    independently-drifting rule.
    """
    def root(reference):
        # "st0845-v1-1" -> "st0845": the plan covers the standard itself, not a
        # particular version of its KSB list.
        return _s(reference).lower().split("-", 1)[0]

    ids, sources = _programme_links(programme_name)
    profile_ids = []
    for source in sources:
        if source.lower().startswith("standard:"):
            return root(source.split(":", 1)[1])
        profile_ids.append(source)

    # A programme can instead name its profile outright, and that profile
    # records the standard it came from -- so follow the link rather than
    # treating the absence of a "standard:" prefix as no standard at all. The
    # profile it names is read even once archived: the programme still applies it.
    for source in profile_ids:
        resolved = resolve_source(source, using="default")
        if resolved.standard_ref:
            return resolved.standard_ref
    if not ids:
        return ""

    return ""
