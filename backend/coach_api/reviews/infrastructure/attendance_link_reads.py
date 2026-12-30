"""Saved coach attendance links and the stored meeting evidence a review may use; reads only."""
from coach_api.models import ReviewAttendanceLink
from coach_api.reviews.domain.attendance_projection import LinkConflict


def saved_links(record):
    return list(ReviewAttendanceLink.objects.using(record._state.db or 'default')
                .filter(calendar_event_id=record.pk, learner_profile_id=record.learner_id).order_by('pk'))


def scoped_snapshot(record, overlay=None):
    from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_snapshot
    snapshot = stored_coach_meeting_snapshot(record)
    if overlay is not None:
        from coach_api.bound_actual_session import bound_session
        from coach_api.migrated_session_scope import has_verified_meeting_evidence, scope_snapshot
        meeting_scoped = has_verified_meeting_evidence(snapshot)
        session = None
        if not meeting_scoped and (overlay.meeting_intelligence or {}).get('actualSession'):
            bound = bound_session(record, overlay=overlay)
            if not bound:
                from coach_api.review_rescheduling import archived_claim
                if not archived_claim(record, overlay.meeting_intelligence['actualSession']):
                    raise LinkConflict('The historical meeting association could not be confirmed.')
            session = bound.context if bound else None
        snapshot = scope_snapshot(record, snapshot, session=session, meeting_scoped=meeting_scoped)
    if snapshot.get('partial') or snapshot.get('selectionError') or not (snapshot.get('storage') or {}).get('stored'):
        raise LinkConflict('Saved meeting evidence is unavailable or ambiguous. Reload the Review.')
    return snapshot
