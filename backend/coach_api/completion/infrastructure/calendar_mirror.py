"""Copy a review's LMS status onto its own calendar booking, and nothing else."""
from coach_api.models import CoachCalendarEvent, ImportedReviewInstance
from coach_api.reviews.infrastructure.review_sources import booking_for_overlay


def mirror_status(overlay, *, find=None):
    """Mirror LMS local status on only this review's existing calendar row."""
    update = {"status": overlay.status}
    if overlay.status == ImportedReviewInstance.STATUS_COMPLETED:
        update["review_completed_at"] = overlay.completed_at
    calendar = (find or booking_for_overlay)(overlay, lock=True)
    from coach_api.review_followup import follows_booking
    if follows_booking(overlay, calendar):
        from coach_api.review_followup import refresh_followup
        refresh_followup(overlay)
        return  # Review completion must not rewrite the original appointment.
    if calendar:
        CoachCalendarEvent.objects.filter(pk=calendar.pk).update(**update)
