"""Imported Aptem reviews of one learner and family, with the identity checks that pick the previous one."""
from django.db import connections

from learner_api.review_history import _json_value, _sections_by_review, _serialize_review

from coach_api.reviews.domain.migrated_reviews import FAMILY_BY_SOURCE_TYPE


def _text(value):
    return str(value or "").strip()


def _normal(value):
    return " ".join(_text(value).split()).casefold()


def _previous_source_types(family):
    families = {'PR', 'PR_SKILLS_RADAR'} if family in {'PR', 'PR_SKILLS_RADAR'} else {family}
    return [key for key, value in FAMILY_BY_SOURCE_TYPE.items() if value in families]


def _sources(profile_id, family, *, include_progress_family=False):
    from coach_api.shared.infrastructure.databases import get_learner_db_alias

    # Skills Radar carry-forward also calls this reader and must retain its
    # exact-family lookup. Only target follow-up combines both PR variants.
    types = (_previous_source_types(family) if include_progress_family else
             [key for key, value in FAMILY_BY_SOURCE_TYPE.items() if value == family])
    with connections[get_learner_db_alias()].cursor() as cursor:
        cursor.execute('''
            SELECT id, learner_id, aptem_review_id, review_name, review_type,
                   planned_scheduled_date, completed_date, status, review_data
            FROM "Learner".reviews
            WHERE learner_id = %s AND LOWER(BTRIM(review_type)) = ANY(%s)
        ''', [profile_id, types])
        columns = [column[0] for column in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        sections = _sections_by_review(cursor, [row["id"] for row in rows])
    return [(row, _serialize_review(row, sections, historical_presentation=True)) for row in rows]


def _source_identity(row, profile_id, aptem_id):
    data = _json_value(row.get("review_data"), dict, {})
    odata = _json_value(data.get("live_odata"), dict, {})
    return (
        row["learner_id"] == profile_id and bool(_text(row.get("aptem_review_id")))
        and all(_text(value) == str(aptem_id) for value in (
            data.get("aptem_learner_id"), odata.get("LearnerId"),
        ) if value not in (None, ""))
        and all(_text(value) == str(row["aptem_review_id"]) for value in (
            data.get("aptem_review_id"), odata.get("Id"),
        ) if value not in (None, ""))
    )


def _programme(row, review):
    data = _json_value(row.get("review_data"), dict, {})
    odata = _json_value(data.get("live_odata"), dict, {})
    return _normal(review.get("historicalProgramme") or odata.get("ProgramName"))


def _historical_summary(review):
    # This reads a captured Aptem section, not a mapping of editable/AI fields.
    sections = [s for s in review.get("sections", []) if _normal(s.get("name")) == "meeting summary"]
    if len(sections) != 1:
        return ""
    section = sections[0]
    values = [field["value"].strip() for field in section.get("fields", [])
              if isinstance(field, dict) and isinstance(field.get("value"), str)
              and field["value"].strip() not in {"", "EMPTY_STRING"}]
    return "\n\n".join(values) if values else _text(section.get("rawText"))
