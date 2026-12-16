"""Read attendance membership from the same effective plan as My Learning."""
from types import SimpleNamespace

from .identity import learner_profile_for_source
from .learning_plan import (
    install_canonical_training_plan_module_ids,
)
from .models import EnrolmentUser, LearnerProfile, LearnerTrainingPlanModule
from .weekly_read_cache import reuse_weekly_read


def assigned_module_ids(source):
    # Attendance is a current-ownership decision. Resolve the exact enrolment
    # bridge without repairing it, and never fall through to Created_users JSON
    # when the canonical owner is absent or has an empty plan.
    if not hasattr(source, '_canonical_training_plan'):
        source_id = getattr(source, 'pk', None) or getattr(source, 'id', None)
        profile = learner_profile_for_source(
            source, source_id, heal=False, fields=('id', 'enrolment_id'),
        )
        if profile is None:
            return []
        install_canonical_training_plan_module_ids(source, profile)
    return [
        str(entry['moduleId'])
        for entry in source._canonical_training_plan
        if entry.get('moduleId')
    ]


def roster_sources(alias='enrolment'):
    """Compatibility collection backed by normalized memberships in two reads."""
    sources = list(EnrolmentUser.all_learners.using(alias).values('id', 'username', 'email'))
    memberships = {}
    rows = LearnerTrainingPlanModule.objects.using(alias).filter(
        learner__enrolment_id__isnull=False, retired_at__isnull=True,
    ).values_list('learner__enrolment_id', 'curriculum_module_id').order_by(
        'learner__enrolment_id', 'position', 'id'
    )
    for enrolment_id, module_id in rows:
        if module_id:
            memberships.setdefault(enrolment_id, []).append({'moduleId': str(module_id)})
    return [SimpleNamespace(
        pk=row['id'], username=row['username'], email=row['email'],
        training_plan=memberships.get(row['id'], []), learning_plan=[],
    ) for row in sources]


@reuse_weekly_read
def module_roster(module_id):
    """Effective members with existing profiles, without provisioning anything.

    Read presets in bulk so an inherited roster does not issue one query per
    learner. Resolve profile identity by enrolment id, never by a guessed name.
    """
    if not module_id:
        return []
    profiles = list(
        LearnerProfile.objects.using('enrolment')
        .filter(plan_modules__curriculum_module_id=module_id, enrolment_id__isnull=False)
        .values('id', 'enrolment_id', 'email', 'full_name')
        .distinct()
    )
    if not profiles:
        return []
    source_rows = EnrolmentUser.all_learners.using('enrolment').filter(
        pk__in=[profile['enrolment_id'] for profile in profiles]
    ).values('id', 'email', 'username')
    sources = {row['id']: row for row in source_rows}
    return [{
        'learner_profile_id': profile['id'],
        'learner_email': str(sources.get(profile['enrolment_id'], {}).get('email') or profile['email'] or '').strip().casefold(),
        'learner_name': sources.get(profile['enrolment_id'], {}).get('username') or profile['full_name'] or '',
    } for profile in profiles]
