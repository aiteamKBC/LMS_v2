"""SQL and lookup of a scoped learner's audit assignment evidence.

Moved from login/advanced_admin.py unchanged.
"""
from django.db import connections


_FILE_ASSIGNMENT_EVIDENCE_SQL = "lower(btrim(e.evidence_kind)) = 'file'"
_MISC_ASSIGNMENT_EVIDENCE_SQL = (
    "lower(btrim(coalesce(e.component_name, ''))) ~ "
    "'(additional|additioinal)[[:space:]]+job[[:space:]]+activit(y|ies)|miscellan'"
)
_ASSIGNMENT_CHECK_SQL = '''a.record_kind = 'record'
    and lower(coalesce(a.source_data->>'categoryCode', '')) in ('', 'a')
    and (
    lower(coalesce(a.source_data->>'categoryCode', '')) = 'a'
    or coalesce(a.source_data->>'Category', a.source_data->>'category',
                a.source_data->>'type', a.source_data->>'kind', '') ~* 'assignment'
    or a.title ~* 'assignment')'''


def _assignment_evidence(profile, evidence_id):
    """Resolve a checked assignment or Misc File for this learner."""
    with connections['enrolment'].cursor() as cursor:
        cursor.execute(f'''select e.evidence_id, e.evidence_name, e.file_blob,
                   e.report_blob, e.component_id
            from fetching_evidence.evidence_items e
            where e.learner_id = %s and e.evidence_id = %s
              and {_FILE_ASSIGNMENT_EVIDENCE_SQL}
              and (exists (select 1 from "Last_audit".assigments_check a
                    where a.aptem_id = e.learner_id and {_ASSIGNMENT_CHECK_SQL}
                      and (a.source_data->>'activityId' = e.component_id::text
                           or a.source_data->>'evidence_id' = e.evidence_id::text
                           or a.source_data->>'EvidenceId' = e.evidence_id::text))
                   or {_MISC_ASSIGNMENT_EVIDENCE_SQL})
            limit 1''', [profile.aptem_id, evidence_id])
        return cursor.fetchone()
