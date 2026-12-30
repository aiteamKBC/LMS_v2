"""Programme dates and the first-evidence date for the report profile."""
from datetime import date

from old_otjh.previous_records.infrastructure.query_transport import source_query


def programme_dates(learner):
    # Only the authenticated Aptem identity and an exact programme match; no
    # name-based cross-person matching and no arbitrary choice between dates.
    contracts = source_query('''SELECT DISTINCT program_start_date AS start_date, planned_end_date
        FROM fetching_evidence.aptem_cv_contracts_probe WHERE learner_id=%s
        AND (lower(btrim(current_programme))=lower(btrim(%s))
             OR lower(btrim(program_name))=lower(btrim(%s)))
        AND program_start_date IS NOT NULL LIMIT 2''',
        [learner['aptem_id'], learner['programme'], learner['programme']])
    return dict(contracts[0]) if len(contracts) == 1 else {'start_date': None, 'planned_end_date': None}


def report_profile(learner):
    profile = programme_dates(learner)
    profile['first_evidence_date'] = None
    if not profile['start_date']:
        return profile
    # Same first-evidence definition as the audit report: after programme start,
    # excluding welcome material, deleted/archived records, including overrides.
    candidates = source_query('''SELECT coalesce(o.evidence_date::text, item->>'created_date') AS evidence_date
        FROM fetching_evidence.learner_evidence e
        CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(e.evidence)='array'
            THEN e.evidence ELSE '[]'::jsonb END) item
        LEFT JOIN "Audit".learner_evidence_overrides o
            ON o.learner_id=e.learner_id AND o.is_uploaded=false
            AND o.source_evidence_id::text=item->>'id'
        WHERE e.learner_id=%s AND o.deleted_at IS NULL AND o.archived_at IS NULL
          AND ltrim(lower(coalesce(item->>'name',''))) NOT LIKE 'welcome%%'
          AND ltrim(lower(coalesce(item->>'component_name',''))) NOT LIKE 'welcome%%'
        UNION ALL SELECT evidence_date::text FROM "Audit".learner_evidence_overrides
        WHERE learner_id=%s AND is_uploaded=true AND deleted_at IS NULL AND archived_at IS NULL
          AND ltrim(lower(coalesce(document_name,''))) NOT LIKE 'welcome%%'
          AND ltrim(lower(coalesce(component_name,''))) NOT LIKE 'welcome%%' ''',
        [learner['aptem_id'], learner['aptem_id']])
    dates = []
    for item in candidates:
        try:
            value = date.fromisoformat(str(item['evidence_date'])[:10])
            if value >= date.fromisoformat(str(profile['start_date'])[:10]):
                dates.append(value)
        except (ValueError, TypeError):
            continue
    profile['first_evidence_date'] = min(dates) if dates else None
    return profile
