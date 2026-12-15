"""SQL pieces of the marking queue, and reading marking rows from the Aptem extract database."""

from coach_api.shared.infrastructure.connections import get_aptem_connection_string
from learner_api.submission_audit import SUBMISSION_AUDIT_COLUMNS
from psycopg.rows import dict_row
import psycopg


#: A draft is work the learner saved but has not handed in, so it is not the
#: coach's to mark. Without this the queue's All tab listed drafts (rendered as
#: "Pending" by the SPA's fallback label) that no status tab would ever show.
#: ``is distinct from`` keeps any row with a NULL status, as before.
MARKING_QUEUE_EXCLUDE_DRAFTS_SQL = (
    "activity_type <> 'extra_activity' and status is distinct from 'draft'"
)


def fetch_marking_rows(case_owner: str, case_owner_id: int | None = None) -> list[dict]:
    connection_string = get_aptem_connection_string()
    if not connection_string:
        raise RuntimeError("APTEMAUTOEXTRACTINGDATABASE is not configured.")

    query = """
        select
            "FullName" as full_name,
            "Email" as learner_email,
            "Subscription Status" as subscription_status,
            "CaseOwner ID" as case_owner_id,
            "ElapsedDays" as elapsed_days,
            "Phone" as phone,
            "CountEvidencePending" as count_evidence_pending,
            "Evidence Accepted" as evidence_accepted,
            "Evidence Reffered" as evidence_referred,
            "Referred Closure" as referred_closure,
            "Total Evidence" as total_evidence,
            "Last Snapshot CountApproved" as last_snapshot_count_approved,
            "Last Snapshot Date" as last_snapshot_date,
            "Start-Date" as start_date,
            "Status" as status,
            "CaseOwner" as case_owner,
            "LearnerId" as learner_id,
            "LastSubDate" as last_sub_date
        from public."Require Marking"
        where lower(trim(coalesce("CaseOwner", ''))) = lower(trim(%s))
           or (%s is not null and "CaseOwner ID" = %s)
        order by coalesce("CountEvidencePending", 0) desc,
                 coalesce("ElapsedDays", 0) desc,
                 "FullName"
    """

    with psycopg.connect(connection_string, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(query, (case_owner, case_owner_id, case_owner_id))
            return list(cur.fetchall())


# Display labels belong to the canonical profile/programme, not to copied
# columns on learning_reflection_submissions. Use the same projection for
# list/detail, AI readers and the coach decision's audit RETURNING clause.
MARKING_LEARNER_NAME_SQL = """(SELECT owner.full_name FROM "Learner".learners owner
    WHERE owner.id=learning_reflection_submissions.learner_id
      AND owner.learner_type=learning_reflection_submissions.learner_kind)"""
MARKING_PROGRAMME_NAME_SQL = """(SELECT programme.name FROM "Learner".learners owner
    LEFT JOIN curriculum.programmes programme ON programme.programme_id=owner.programme_id
    WHERE owner.id=learning_reflection_submissions.learner_id
      AND owner.learner_type=learning_reflection_submissions.learner_kind)"""
MARKING_AUDIT_SQL = ', '.join({
    'learner_name': f'{MARKING_LEARNER_NAME_SQL} AS learner_name',
    'programme_name': f'{MARKING_PROGRAMME_NAME_SQL} AS programme_name',
}.get(column, column) for column in SUBMISSION_AUDIT_COLUMNS)
# Compatibility names for importers of the split modules.
MARKING_QUEUE_LEARNER_NAME_SQL = MARKING_LEARNER_NAME_SQL
MARKING_QUEUE_PROGRAMME_NAME_SQL = MARKING_PROGRAMME_NAME_SQL


MARKING_QUEUE_COLUMNS = f"""
    id, learner_kind,
    (SELECT owner.enrolment_id FROM "Learner".learners owner
      WHERE owner.id=learning_reflection_submissions.learner_id
        AND owner.learner_type=learning_reflection_submissions.learner_kind) AS learner_id,
    {MARKING_LEARNER_NAME_SQL} AS learner_name,
    {MARKING_PROGRAMME_NAME_SQL} AS programme_name,
    activity_type, activity_id, activity_title, module_title,
    week_title, planned_otjh, status, learning_reflection,
    ksb_codes, ksb_weights, ksb_explanations, confidence_before, confidence_after,
    application_type, application_text, evidence_files,
    evidence_consent_confirmed, selected_benefits,
    benefit_explanation, actual_time_hours,
    completed_during_paid_hours, date_completed, otjh_confirmed,
    signed_declaration, quality_score, coach_feedback, reviewed_by,
    reviewed_at, submitted_at, full_submission
"""


# A reflection row is owned by both the canonical learner profile and its
# learner kind. Keep this predicate beside every coach-side ownership filter.
MARKING_QUEUE_CANONICAL_OWNER_SQL = """
    exists (
        select 1 from "Learner".learners reflection_owner
         where reflection_owner.id = learning_reflection_submissions.learner_id
           and reflection_owner.learner_type = learning_reflection_submissions.learner_kind
    )
"""
