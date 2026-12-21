"""The imported workbook scope: admit a learner profile only when its Aptem ID is in scope, and read scoped learner rows and components.

Moved from login/advanced_admin.py unchanged.
"""
from learner_api.models import EnrolmentUser, LearnerProfile
from login.models import AdvancedAdminLearnerScope


def _profile_in_scope(profile_id):
    profile = (LearnerProfile.objects
               .only('id', 'aptem_id', 'enrolment_id', 'uuid', 'full_name', 'email',
                     'programme_id', 'programme_status', 'learner_type', 'cohort_id',
                     'group_id', 'coach_name')
               .filter(pk=profile_id)
               .first())
    if profile is None or profile.aptem_id is None:
        return None
    if not AdvancedAdminLearnerScope.objects.filter(aptem_id=str(profile.aptem_id)).exists():
        return None
    return profile


def _learner_row(profile, programme_code):
    return {
        'id': profile.id,
        'name': profile.full_name,
        'programme': profile.programme,
        'programmeCode': programme_code,
        'programmeStatus': profile.programme_status,
        'cohort': profile.cohort,
        'group': profile.group_name,
        'coach': profile.coach_name,
        'lmsLinked': profile.enrolment_id is not None,
    }


def _scoped_component(profile, component_id):
    from learner_api.learner_detail import build_learner_detail

    source = EnrolmentUser.all_learners.get(pk=profile.enrolment_id)
    detail = build_learner_detail(source, source.id, compact=True, read_only=True)
    matches = [item for item in detail.get('components') or []
               if str(item.get('componentId') or '') == component_id]
    return (source, matches[0]) if len(matches) == 1 else (source, None)
