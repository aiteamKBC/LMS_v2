"""Copy a coach's saved MCM mark to the same learner's Monthly Log."""
import logging
from datetime import date

from learner_api.models import LearnerProfile


logger = logging.getLogger("coach_api.mcm_monthly_log")
FAILURE_MESSAGE = 'Your MCM signature was saved, but the Monthly Log could not be signed. Retry the Monthly Log below.'


def reporting_month(target_date):
    try:
        return date.fromisoformat(str(target_date)[:10]).strftime('%Y-%m')
    except (TypeError, ValueError):
        return None


def linked_learner(profile_id):
    """Require the exact profile-to-enrolment link before writing another record."""
    from learner_api import canonical_learning as canonical

    profile = LearnerProfile.objects.using('enrolment').filter(pk=profile_id).only('id', 'enrolment_id').first()
    if not profile or not profile.enrolment_id:
        raise ValueError('The MCM learner has no linked enrolment record.')
    owner = canonical.require_profile(profile.enrolment_id)
    if int(owner['id']) != int(profile_id):
        raise ValueError('The MCM learner association changed.')
    return {**owner, 'id': profile.enrolment_id, '_profile': owner, '_canonical_profile': owner}


def sync(profile_id, target_date, signature, signer_name):
    """MCM commit happens first; a failed reporting write stays retryable."""
    month = reporting_month(target_date)
    if not month:
        return {'status': 'failed', 'message': 'The MCM reporting month is unavailable.'}
    try:
        from learner_api import monthly_logs
        learner = linked_learner(profile_id)
        copied = monthly_logs.mirror_mcm_coach_signature(learner, month, signature, signer_name)
        return {**copied, 'month': month}
    except Exception:
        # Do not log the image, learner identity, or SQL values.
        logger.warning('MCM coach signature could not be copied to Monthly Logs.')
        return {'status': 'failed', 'month': month, 'message': FAILURE_MESSAGE}


def status(profile_id, target_date):
    """Show an outstanding retry after a reload without re-signing the MCM."""
    month = reporting_month(target_date)
    if not month:
        return {'status': 'failed', 'message': 'The MCM reporting month is unavailable.'}
    try:
        from learner_api import monthly_logs
        learner = linked_learner(profile_id)
        signed = any(row['report_month'] == month and row['signer_role'] == 'coach'
                     for row in monthly_logs.signatures(learner))
    except Exception:
        logger.warning('MCM coach Monthly Log signature status could not be checked.')
        return {'status': 'failed', 'month': month, 'message': FAILURE_MESSAGE}
    return {'status': 'synced' if signed else 'pending', 'month': month,
            **({} if signed else {'message': FAILURE_MESSAGE})}
