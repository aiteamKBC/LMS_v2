"""Scoped learner list, one learner's header and the CSRF token for the Advanced Admin console.

Moved from login/advanced_admin.py unchanged.
"""
from django.db import DatabaseError
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_ADVANCED_ADMIN
from learner_api.models import LearnerProfile
from login.learner_review.domain.review_values import _learner_list_sort_key
from login.learner_review.infrastructure.learner_scope import _learner_row, _profile_in_scope
from login.models import AdvancedAdminLearnerScope
from login.permissions import require_access


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learners(request):
    try:
        scope = {
            aptem_id: (programme_code, created_at)
            for aptem_id, programme_code, created_at in
            AdvancedAdminLearnerScope.objects.values_list(
                'aptem_id', 'programme_code', 'created_at')
        }
        initial_ids = set(sorted(scope, key=lambda aptem_id:
            (scope[aptem_id][1], aptem_id))[:10])
        ids = [int(value) for value in scope]
        profiles = LearnerProfile.objects.filter(aptem_id__in=ids).only(
            'id', 'aptem_id', 'enrolment_id', 'full_name', 'programme_id',
            'programme_status', 'cohort_id', 'group_id', 'coach_name')
        profiles = sorted(profiles, key=lambda profile: _learner_list_sort_key(
            profile, scope[str(profile.aptem_id)][0], initial_ids))
        rows = [_learner_row(profile, scope[str(profile.aptem_id)][0]) for profile in profiles]
        return JsonResponse({'count': len(rows), 'learners': rows})
    except DatabaseError:
        return JsonResponse({'error': 'Learner scope is unavailable.'}, status=503)


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_detail(request, profile_id):
    try:
        profile = _profile_in_scope(profile_id)
        if profile is None:
            return JsonResponse({'error': 'Learner not found.'}, status=404)
        scope = AdvancedAdminLearnerScope.objects.get(aptem_id=str(profile.aptem_id))
        row = _learner_row(profile, scope.programme_code)
        row.update(email=profile.email, learnerType=profile.learner_type,
                   enrolmentId=profile.enrolment_id)
        return JsonResponse({'learner': row})
    except DatabaseError:
        return JsonResponse({'error': 'Learner record is unavailable.'}, status=503)


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def csrf_token(request):
    return JsonResponse({'csrfToken': get_token(request)})
