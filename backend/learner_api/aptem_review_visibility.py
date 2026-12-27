"""Current-list visibility for imported reviews checked against modern Aptem."""

import json


CURRENT = "current"
ABSENT = "absent"
UNKNOWN = "unknown"


def modern_review_state(row):
    """Classify only a complete, identity-matched modern Planned/Finished check.

    Unknown rows retain their existing visibility. Classic Aptem visibility is
    intentionally independent of the modern Planned/Finished lists.
    """
    data = row.get("review_data") or {}
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            return UNKNOWN
    if not isinstance(data, dict):
        return UNKNOWN
    modern = data.get("aptem_modern")
    if not isinstance(modern, dict):
        return UNKNOWN
    review_id = str(row.get("aptem_review_id") or "").strip()
    learner_id = str(data.get("aptem_learner_id") or "").strip()
    if (modern.get("verified") is not True
            or modern.get("both_tabs_complete") is not True
            or not review_id or not learner_id
            or str(modern.get("aptem_review_id") or "").strip() != review_id
            or str(modern.get("aptem_learner_id") or "").strip() != learner_id):
        return UNKNOWN
    if modern.get("current") is True:
        return CURRENT
    if modern.get("current") is False:
        return ABSENT
    return UNKNOWN


def confirmed_absent_sql(alias="reviews"):
    """Postgres predicate matching :func:`modern_review_state` for aggregates."""
    data = f"{alias}.review_data"
    modern = f"{data} -> 'aptem_modern'"
    return f"""(
        jsonb_typeof({modern}) = 'object'
        AND {data} #> '{{aptem_modern,verified}}' = 'true'::jsonb
        AND {data} #> '{{aptem_modern,both_tabs_complete}}' = 'true'::jsonb
        AND {data} #> '{{aptem_modern,current}}' = 'false'::jsonb
        AND NULLIF(BTRIM({alias}.aptem_review_id), '') IS NOT NULL
        AND NULLIF(BTRIM({data} ->> 'aptem_learner_id'), '') IS NOT NULL
        AND BTRIM({data} #>> '{{aptem_modern,aptem_review_id}}') = BTRIM({alias}.aptem_review_id)
        AND BTRIM({data} #>> '{{aptem_modern,aptem_learner_id}}') = BTRIM({data} ->> 'aptem_learner_id')
    )"""
