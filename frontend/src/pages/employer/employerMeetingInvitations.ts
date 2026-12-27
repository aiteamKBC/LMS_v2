import type { EmployerTeamsMeeting } from '@/api/employerMeetings';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';

type ReviewMeeting = {
  learner: Pick<EmployerLearnerCard, 'id' | 'kind' | 'name'>;
  event: LearnerCalendarEvent;
  presentation: { booked: boolean; joinUrl: string | null };
};

function numberedReview(title: string, learnerName: string, occurrence?: number | null) {
  const normalize = (value: string) => value.trim().toLowerCase().replace(/[–—]/g, '-').replace(/\s+/g, ' ');
  let value = normalize(title);
  const name = normalize(learnerName);
  if (name && value.startsWith(name)) {
    const suffix = value.slice(name.length);
    if (/^\s*(?:-|:|\|)\s*/.test(suffix)) value = suffix.replace(/^\s*(?:-|:|\|)\s*/, '');
  }
  const match = /^progress review(?:\s*#?\s*(\d+))?$/.exec(value);
  if (!match) return null;
  const number = match[1] ? Number(match[1]) : occurrence;
  if (!number || (match[1] && occurrence && number !== occurrence)) return null;
  return number;
}

/** Presentation only: a numbered external invitation does not create or change an LMS booking. */
export function matchReviewInvitations<T extends ReviewMeeting>(reviews: T[], invitations: EmployerTeamsMeeting[]) {
  const matches = new Map<T, EmployerTeamsMeeting>();
  const candidates = (invitation: EmployerTeamsMeeting) => {
    // Group invitations and ambiguous titles must remain independently visible.
    if (invitation.learners.length !== 1) return [];
    const owner = invitation.learners[0];
    return reviews.filter(({ learner, event, presentation }) => {
      if (learner.kind !== owner.kind || learner.id !== owner.id) return false;
      const number = numberedReview(event.title, learner.name, event.occurrenceNumber);
      if (number === null || number !== numberedReview(invitation.title, learner.name)) return false;
      if (!presentation.booked) return true;
      // Booked reviews need the actual appointment too; a matching subject
      // alone must never conceal a separate or rescheduled Teams invitation.
      return event.scheduledDate === invitation.scheduledDate
        && event.scheduledTime?.slice(0, 5) === invitation.scheduledTime
        && event.durationMinutes > 0
        && Date.parse(invitation.endsAt) - Date.parse(invitation.startsAt) === event.durationMinutes * 60_000;
    });
  };
  const pairs = invitations.map(invitation => ({ invitation, reviews: candidates(invitation) }));
  for (const { invitation, reviews: possible } of pairs) {
    if (possible.length !== 1) continue;
    const review = possible[0];
    if (review.event.bookingReserved) continue;
    if (review.presentation.booked) {
      if (!review.presentation.joinUrl || review.event.invited === false
        || (review.event.syncState && review.event.syncState !== 'synced')) continue;
    } else if (review.event.calendarEventKey) continue;
    if (pairs.filter(pair => pair.reviews.includes(review)).length !== 1) continue;
    matches.set(review, invitation);
  }
  return matches;
}
