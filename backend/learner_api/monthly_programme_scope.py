"""Programme identity for new monthly signoffs and current-programme reads.

Existing signatures remain stored and linked to their historical target. Imported
signoffs retain their existing interpretation; new LMS keys name the programme.
"""


def signature_programme_key(owner, enrolment_id):
    programme = str(owner.get('programme_id') or '').strip()
    base = f'lms:{enrolment_id}'
    return f'{base}:programme:{programme}' if programme else base


def signature_scope_sql(alias='s'):
    if alias not in {'s', 'signatures'}:
        raise ValueError('Unsupported signature alias')
    return f'''(
      {alias}.source_system IS DISTINCT FROM 'lms'
      OR ({alias}.source_ref NOT LIKE 'lms-monthly:%%' AND {alias}.source_ref NOT LIKE 'lms-mcm:%%')
      OR EXISTS (
        SELECT 1 FROM "Learner".learners signature_owner
        WHERE signature_owner.id={alias}.learner_id AND (
          ({alias}.monthly_target_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM "Learner".learner_monthly_targets signature_target
            WHERE signature_target.id={alias}.monthly_target_id
              AND signature_target.learner_id={alias}.learner_id
              AND signature_target.report_month={alias}.report_month
              AND coalesce(signature_target.programme_profile_id,'')=''
              AND (signature_target.programme_id IS NOT DISTINCT FROM signature_owner.programme_id
                OR (signature_target.programme_id IS NULL AND NOT EXISTS (
                  SELECT 1 FROM "Learner".learner_monthly_targets exact_target
                  WHERE exact_target.learner_id={alias}.learner_id
                    AND exact_target.report_month={alias}.report_month
                    AND coalesce(exact_target.programme_profile_id,'')=''
                    AND exact_target.programme_id IS NOT DISTINCT FROM signature_owner.programme_id)))))
          OR ({alias}.monthly_target_id IS NULL AND (
            {alias}.programme_key='lms:' || signature_owner.enrolment_id::text
                || ':programme:' || signature_owner.programme_id
            OR ({alias}.programme_key NOT LIKE 'lms:%%:programme:%%'
                AND NOT EXISTS (
                  SELECT 1 FROM "Learner".learner_monthly_targets other_target
                  WHERE other_target.learner_id={alias}.learner_id
                    AND other_target.report_month={alias}.report_month
                    AND (coalesce(other_target.programme_profile_id,'')<>''
                      OR (other_target.programme_id IS NOT NULL
                          AND other_target.programme_id IS DISTINCT FROM signature_owner.programme_id))))
          ))
        )
      )
    )'''
