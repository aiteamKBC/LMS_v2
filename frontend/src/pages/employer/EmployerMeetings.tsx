import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { useEffect, useMemo, useState } from 'react';
import { CalendarDays, UserRound, Video } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { fetchEmployerTeamsMeetings, type EmployerTeamsMeetings } from '@/api/employerMeetings';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
import { employerReviewBookingClient } from '@/api/employerReviewBooking';
import MeetingBookingDialog from '@/pages/learner/reviews/MeetingBookingDialog';
import { BookingErrorBoundary } from '@/components/feature/BookingErrorBoundary';
import { meetingBookingWarning } from '@/pages/learner/reviews/meetingBooking';
import { presentReview } from '@/pages/learner/progress-reviews/reviewPresentation';
import { meetingTimeRange } from '@/pages/learner/reviews/featuredSession';
import { formatReviewDate, learnerHref, learnerReviewHref, learnerKey, nextReview, progressReviews, type DashboardReviews } from './employerDashboardData';
import { matchPlannedReviewInvitations } from './employerMeetingInvitations';
import styles from './EmployerPortalPage.module.css';

export function EmployerMeetings({ employerId, learners, reviews, today, returnState, onBooked }: {
  employerId: string; learners: EmployerLearnerCard[]; reviews: DashboardReviews; today: string; returnState?: unknown; onBooked?: () => void;
}) {
  const [booking, setBooking] = useState<{ learner: EmployerLearnerCard; event: LearnerCalendarEvent } | null>(null);
  const [notice, setNotice] = useState('');
  const bookingClient = useMemo(() => booking
    ? employerReviewBookingClient(employerId, booking.learner.kind, booking.learner.id, booking.event.eventKey) : undefined,
  [employerId, booking]);
  const [attempt, setAttempt] = useState(0);
  const [teams, setTeams] = useState<{ employerId: string; data?: EmployerTeamsMeetings; error?: boolean }>({ employerId });
  useEffect(() => {
    const controller = new AbortController();
    setTeams({ employerId });
    void fetchEmployerTeamsMeetings(employerId, controller.signal)
      .then(data => { if (!controller.signal.aborted) setTeams({ employerId, data }); })
      .catch(() => { if (!controller.signal.aborted) setTeams({ employerId, error: true }); });
    return () => controller.abort();
  }, [employerId, attempt]);
  const currentTeams = teams.employerId === employerId ? teams : undefined;
  const teamsLoading = !currentTeams?.data && !currentTeams?.error;
  const teamsFailed = currentTeams?.error || (currentTeams?.data && currentTeams.data.status !== 'ready');
  const loading = learners.some(learner => !reviews[learnerKey(learner)] || reviews[learnerKey(learner)].status === 'loading');
  const failed = learners.some(learner => reviews[learnerKey(learner)]?.status === 'error');
  const reviewMeetings = learners.flatMap(learner => progressReviews(reviews[learnerKey(learner)]?.data || [])
    .map(event => {
      const presentation = presentReview(event, undefined, today, undefined, 'employer');
      return { learner, event, presentation,
        date: presentation.booked ? event.scheduledDate : event.targetDate || event.date || event.scheduledDate };
    }));
  const nextReviews = new Set(learners.map(learner => nextReview(progressReviews(reviews[learnerKey(learner)]?.data || []), today)));
  const meetings = reviewMeetings.filter(({ event }) => nextReviews.has(event));
  const normalUrl = (value: string) => {
    try { const url = new URL(value); return url.protocol === 'https:' && !url.username && !url.password ? url.href : ''; }
    catch { return ''; }
  };
  const teamsInvitations = currentTeams?.data?.meetings || [];
  const plannedInvitations = matchPlannedReviewInvitations(reviewMeetings, teamsInvitations);
  const combinedInvitations = new Set(meetings.map(meeting => plannedInvitations.get(meeting)).filter(Boolean));
  const invitations = teamsInvitations.filter(invitation => !combinedInvitations.has(invitation) && !meetings.some(({ learner, event, presentation }) =>
    invitation.learners.length === 1 && invitation.learners[0].id === learner.id && invitation.learners[0].kind === learner.kind &&
    presentation.joinUrl && normalUrl(presentation.joinUrl) === normalUrl(invitation.joinUrl)
    && event.scheduledDate === invitation.scheduledDate && event.scheduledTime?.slice(0, 5) === invitation.scheduledTime));
  const count = meetings.length + invitations.length;
  const timeline = [
    ...meetings.map(meeting => ({ kind: 'lms' as const,
      when: plannedInvitations.has(meeting)
        ? `${plannedInvitations.get(meeting)!.scheduledDate}T${plannedInvitations.get(meeting)!.scheduledTime}`
        : `${meeting.date || '9999-12-31'}T${meeting.presentation.booked ? meeting.event.scheduledTime || '23:59' : '23:59'}`, meeting })),
    ...invitations.map(invitation => ({ kind: 'teams' as const, when: `${invitation.scheduledDate}T${invitation.scheduledTime}`, invitation })),
  ].sort((a, b) => a.when.localeCompare(b.when));
  return <section className={styles.panel} aria-labelledby="employer-meetings">
    <header className={styles.panelHeader}><h2 id="employer-meetings"><CalendarDays size={21} />Meetings to attend{count > 0 ? ` (${count})` : ''}</h2></header>
    <p className={styles.chartCaption}>Planned reviews, LMS bookings and Teams invitations with your learners. Planned dates are awaiting booking. Teams calendars checked for the next 90 days. Times shown in UK time.</p>
    <div className={styles.meetingList}>
      {timeline.map(item => {
        if (item.kind === 'teams') {
          const { invitation } = item;
          const joinUrl = normalUrl(invitation.joinUrl);
          return <article key={`teams:${invitation.id}`} className={styles.meetingItem}>
            <div>
              <div>{invitation.learners.map(learner => <Link key={`${learner.kind}:${learner.id}`} className={styles.learnerName} to={learnerHref(employerId, learner, 'reviews')} state={returnState}>{learner.name} </Link>)}</div>
              <strong className={styles.reviewTitle}>{invitation.title}</strong>
              <span className={styles.meetingWhen}><CalendarDays size={14} />{formatReviewDate(invitation.scheduledDate)} · {invitation.scheduledTime} – {invitation.endTime}</span>
              <small>Teams invitation</small>
              {invitation.coachName && <small className={styles.meetingCoach}><UserRound size={13} />With {invitation.coachName}</small>}
            </div>
            <div className={styles.meetingActions}>
              {joinUrl && <a className={styles.viewButton} href={joinUrl} target="_blank" rel="noopener noreferrer" aria-label={`Join Teams: ${invitation.title}`}><Video size={16} />Join meeting</a>}
            </div>
          </article>;
        }
        const { learner, event, presentation, date } = item.meeting;
        const invitation = plannedInvitations.get(item.meeting);
        const syncPending = event.invited === false || Boolean(event.syncState && event.syncState !== 'synced');
        const joinUrl = invitation ? normalUrl(invitation.joinUrl) : presentation.booked && !syncPending ? presentation.joinUrl : null;
        const importedType = event.importedReview?.type.trim().toLowerCase();
        const canBook = !invitation && !presentation.booked && !event.bookingReserved
          && ['not-scheduled', 'planned', 'scheduled'].includes(event.status)
          && ['progress-review', 'review'].includes(event.source)
          && (!event.importedReview || (!event.importedReview.completedDate
            && ['progress review', 'progress review (+ skills radar)'].includes(importedType || '')));
        return <article key={`${learnerKey(learner)}:${event.eventKey}`} className={styles.meetingItem}>
          <div><Link className={styles.learnerName} to={learnerHref(employerId, learner, 'reviews')} state={returnState}>{learner.name}</Link>
            <Link className={styles.reviewTitle} to={learnerReviewHref(employerId, learner, event.eventKey)} state={returnState}>{event.title}{event.occurrenceNumber ? ` #${event.occurrenceNumber}` : ''}</Link>
            <span className={styles.meetingWhen}><CalendarDays size={14} />{invitation
              ? <>{formatReviewDate(invitation.scheduledDate)} · {invitation.scheduledTime} – {invitation.endTime}</>
              : presentation.booked
              ? <>{formatReviewDate(date)} · {meetingTimeRange(event)}</>
              : <>Planned{date ? ` date: ${formatReviewDate(date)}` : ' date to be confirmed'} · Time to be confirmed</>}</span>
            {invitation && <small>Teams invitation{date ? ` · Planned review date: ${formatReviewDate(date)}` : ''}</small>}
            <small className={styles.meetingCoach}><UserRound size={13} />{event.coachName ? `With ${event.coachName}` : 'Coach to be confirmed'}</small>
          </div>
          <div className={styles.meetingActions}>
            {canBook && <button type="button" className={styles.viewButton} aria-label={`Book time for ${learner.name}: ${event.title}`}
              onClick={() => { setNotice(''); setBooking({ learner, event }); }}><CalendarDays size={16} />Book time</button>}
            {joinUrl ? <a className={styles.viewButton} href={joinUrl} target="_blank" rel="noopener noreferrer" aria-label={`Join ${learner.name}: ${event.title}`}><Video size={16} />Join meeting</a>
              : <span className={styles.unavailable}>{!presentation.booked ? 'Awaiting booking with the coach.'
                : syncPending ? 'Invitation not confirmed. Contact your coach.' : 'Meeting link not available yet.'}</span>}
            <Link className={`${styles.textButton} ${styles.reviewActionLink}`} to={learnerReviewHref(employerId, learner, event.eventKey)} state={returnState}>View review</Link>
          </div>
        </article>;
      })}
      {loading && <p  className={styles.caption}><LoadingSkeleton label="Loading planned and booked meetings…" variant="rows" /></p>}
      {teamsLoading && <LoadingSkeleton label="Checking Teams invitations" variant="rows" />}
      {teamsFailed && <div role="alert"><p className={styles.caption}>Some Teams invitations could not be checked. Available LMS bookings are still shown.</p><button type="button" className={styles.textButton} onClick={() => setAttempt(value => value + 1)}>Retry Teams invitations</button></div>}
      {failed && <p className={styles.caption}>Some meetings could not be loaded. Use Try again above.</p>}
      {!count && !loading && !failed && !teamsLoading && !teamsFailed && <p className={styles.caption}>No planned reviews, upcoming LMS bookings or Teams invitations found.</p>}
    </div>
    {notice && <p role="status" className={styles.caption}>{notice}</p>}
    {booking && bookingClient && <BookingErrorBoundary resetKey={booking.event.eventKey} onClose={() => setBooking(null)}>
      <MeetingBookingDialog key={`${learnerKey(booking.learner)}:${booking.event.eventKey}`}
        session={booking.event} title={`${booking.learner.name}: ${booking.event.title}`}
        learner={{ kind: booking.learner.kind, id: booking.learner.id }} rules={null} bookingClient={bookingClient}
        onClose={() => setBooking(null)} onBooked={response => {
          setNotice(meetingBookingWarning(response.event, response.warning)
            || (response.approvalRequired ? 'Your booking request has been sent for approval.' : 'Your meeting time has been saved.'));
          setBooking(null);
          setAttempt(value => value + 1);
          onBooked?.();
        }} />
    </BookingErrorBoundary>}
  </section>;
}
