"""Load a review instance the requesting coach may act on."""

from coach_api.auth import authenticated_coach_email
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from django.http import JsonResponse
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows


def _authorized_review_instance(request, instance_id):
    owner_email = authenticated_coach_email(request)
    instance_row = review_infrastructure_instance_rows.get_review_instance(clean_text(instance_id))
    if not instance_row:
        return None, JsonResponse({"detail": "Review not found."}, status=404)
    if clean_email(instance_row.get("coach_email")) != clean_email(owner_email):
        return None, JsonResponse({"detail": "Review not found."}, status=404)
    from coach_api.reconciliation_links import for_native
    link = for_native(instance_id)
    if link and request.method != "GET":
        return None, JsonResponse({"detail": "Use the reconciled imported Review form.",
                                   "code": "REVIEW_RECONCILED", "instanceId": link.overlay.event_key}, status=409)
    return instance_row, None
