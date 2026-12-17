"""The evidence-file review queue for a coach's caseload."""

from coach_api.caseload.application.serializers import serialize_caseload_learner
from coach_api.caseload.infrastructure.profiles import fetch_caseload_learner_profiles
from coach_api.marking.domain.rules import MARKING_OVERDUE_DAYS
from coach_api.shared.domain.dates import format_date_value
from coach_api.shared.domain.dates import format_iso_date_value
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import to_int
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from coach_api.shared.infrastructure.relations import LEARNER_EVIDENCE_FILES_RELATION_CANDIDATES
from coach_api.shared.infrastructure.relations import find_existing_relation
from coach_api.shared.infrastructure.relations import first_existing_column
from coach_api.shared.infrastructure.relations import quote_sql_identifier
from coach_api.shared.infrastructure.relations import relation_columns
from datetime import date
from datetime import datetime
from django.db import connections


def fetch_evidence_file_queue(owner_email: str) -> tuple[list[dict], list[dict]]:
    active_rows = fetch_caseload_learner_profiles(owner_email)
    caseload_learners = [
        serialize_caseload_learner(row, refresh_live_snapshots=False)
        for row in active_rows
    ]
    caseload_by_id = {
        str(learner["id"]): learner
        for learner in caseload_learners
        if clean_text(learner.get("id"))
    }
    if not caseload_by_id:
        return [], caseload_learners

    connection = connections[get_learner_db_alias()]
    relation = find_existing_relation(connection, LEARNER_EVIDENCE_FILES_RELATION_CANDIDATES)
    if not relation:
        return [], caseload_learners

    columns = relation_columns(connection, relation)
    learner_id_column = first_existing_column(columns, "learner_profile_id")
    created_at_column = first_existing_column(columns, "created_at", "submitted_at", "uploaded_at", "updated_at")
    if not learner_id_column:
        return [], caseload_learners

    learner_ids = sorted(caseload_by_id.keys(), key=lambda value: int(value) if value.isdigit() else value)
    placeholders = ", ".join(["%s"] * len(learner_ids))
    last_submission_select = (
        f"max({quote_sql_identifier(created_at_column)}) as last_submission"
        if created_at_column
        else "null as last_submission"
    )
    query = f"""
        select
            {quote_sql_identifier(learner_id_column)}::text as learner_id,
            count(*)::int as evidence_count,
            {last_submission_select}
        from {relation}
        where {quote_sql_identifier(learner_id_column)}::text in ({placeholders})
        group by {quote_sql_identifier(learner_id_column)}::text
        order by evidence_count desc, learner_id
    """

    with connection.cursor() as cursor:
        cursor.execute(query, learner_ids)
        rows = cursor.fetchall()

    items = []
    today = date.today()
    for learner_id, evidence_count, last_submission in rows:
        learner = caseload_by_id.get(str(learner_id))
        if not learner:
            continue

        last_submission_date = parse_date_value(last_submission)
        last_submission_day = last_submission_date.date() if isinstance(last_submission_date, datetime) else last_submission_date
        elapsed_days = (today - last_submission_day).days if isinstance(last_submission_day, date) else 0
        count = to_int(evidence_count)
        items.append({
            "id": str(learner_id),
            "learnerId": str(learner_id),
            "learner": learner["name"],
            "initials": learner["initials"],
            "email": learner.get("email"),
            "programme": learner["cohortName"],
            "group": learner["group"],
            "pendingEvidence": count,
            "acceptedEvidence": 0,
            "referredEvidence": 0,
            "totalEvidence": count,
            "lastSubmission": format_date_value(last_submission),
            "lastSubmissionIso": format_iso_date_value(last_submission),
            "isOverdue": elapsed_days > MARKING_OVERDUE_DAYS,
        })

    return items, caseload_learners
