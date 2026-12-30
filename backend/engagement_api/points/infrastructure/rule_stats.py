"""Points rules annotated with how many learners they reached and the points they gave.

Moved from engagement_api/views.py unchanged.
"""
from django.db.models import Count, Sum
from engagement_api.models import PointsRule


def rules_with_stats():
    """PointsRule queryset annotated with grant-derived aggregates.

    `learnersImpacted`/`totalPointsAwarded` aren't stored columns — they're
    computed here from the related PointsGrant rows so they're always
    accurate, even as grants are added later.
    """
    return PointsRule.objects.annotate(
        learners_impacted=Count('grants__enrolment_id', distinct=True),
        total_points_awarded=Sum('grants__points'),
    )
