import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useLocation, useNavigate } from 'react-router-dom';
import { openReviewInstanceForEvent } from '@/api/reviewInstances';
import { reviewCategory } from '@/lib/reviewCategory';
import ProgrammeReviewTimeline from '@/pages/learner/reviews/ProgrammeReviewTimeline';
import type { TimelineStatus } from '@/pages/learner/reviews/reviewTimelineStatus';
import { eventIdentity, fetchCoachCalendarEvents, type CoachReviewGenerationIssue } from './calendarEvents';
import { coachLearnerTimeline, type CoachTimelineCategory } from './coachLearnerTimeline';
import type { CoachCalendarEvent } from './calendarEvents';
import { CoachNextReviewBookingDialog } from './CoachNextReviewBookingDialog';
import ImportedReviewBookingDialog from './ImportedReviewBookingDialog';
import { isImportedPersonalSupportPlan, normalizeResolvedReview, reviewActionMatrix } from './resolvedReviewRows';
import { revealNativeMcmCaseForm } from '@/pages/shared/mcmCasePresentation';
import { reviewInstancePath, reviewInstanceRouteState } from './reviewInstanceNavigation';
import { useImportedMeetingJoin } from './useImportedMeetingJoin';
import styles from './learnerReviewTimelineDialog.module.css';

const categories: { id: CoachTimelineCategory; label: string; timelineLabel: string }[] = [
  { id: 'mcr', label: 'Monthly coaching', timelineLabel: 'Monthly coaching' },
  { id: 'progress-review', label: 'Progress reviews', timelineLabel: 'Progress review' },
  { id: 'review', label: 'Other reviews', timelineLabel: 'Review' },
];

const statusLabels: Record<TimelineStatus, string> = {
  planned: 'Planned', scheduled: 'Scheduled', 'in-progress': 'In Progress',
  'awaiting-attendance': 'Awaiting attendance', 'awaiting-signature': 'Awaiting signatures',
  attended: 'Attended', missed: 'Missed',
};

function dateLabel(value: string | null) {
  if (!value) return 'Not booked';
  const date = new Date(`${value.slice(0, 10)}T12:00:00Z`);
  return Number.isNaN(date.getTime()) ? 'Date unavailable'
    : new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(date);
}

function monthLabel(value: string | null) {
  if (!value) return 'To confirm';
  const date = new Date(`${value.slice(0, 10)}T12:00:00Z`);
  return Number.isNaN(date.getTime()) ? 'To confirm'
    : new Intl.DateTimeFormat('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(date);
}

function completedDateLabel(value?: string | null) {
  if (!value) return 'Date not recorded';
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return dateLabel(value);
  if (!/(Z|[+-]\d{2}:\d{2})$/i.test(value)) return 'Date not recorded';
  const instant = new Date(value);
  return Number.isNaN(instant.getTime()) ? 'Date not recorded'
    : new Intl.DateTimeFormat('en-GB', {
      day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Europe/London',
    }).format(instant);
}

export function LearnerReviewTimelineDialog({ learnerId, learnerName, initialCategory, initialEventId, viewingAsCoach, onEventUpdated, onClose }: {
  learnerId: string;
  learnerName: string;
  initialCategory: CoachTimelineCategory;
  initialEventId: string;
  viewingAsCoach: boolean;
  onEventUpdated: (event: CoachCalendarEvent, notice?: string) => void;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const detailsRef = useRef<HTMLElement>(null);
  const titleId = useId();
  const bookingReadOnlyId = useId();
  const [category, setCategory] = useState<CoachTimelineCategory>(initialCategory);
  const [selectedId, setSelectedId] = useState(initialEventId);
  const [events, setEvents] = useState<CoachCalendarEvent[]>([]);
  const [issues, setIssues] = useState<CoachReviewGenerationIssue[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [bookingEvent, setBookingEvent] = useState<CoachCalendarEvent | null>(null);
  const [bookingNotice, setBookingNotice] = useState<string | null>(null);
  const [revealSelection, setRevealSelection] = useState(0);
  const [openingForm, setOpeningForm] = useState(false);
  const [navigationError, setNavigationError] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const previousOverflow = document.body.style.overflow;
    if (!dialog.open) dialog.showModal();
    document.body.style.overflow = 'hidden';
    return () => {
      if (dialog.open) dialog.close();
      document.body.style.overflow = previousOverflow;
      if (previousFocus?.isConnected) previousFocus.focus();
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    // Fetch on every opening and explicit refresh; the list page may hold an older snapshot.
    fetchCoachCalendarEvents(controller.signal, { includeLiveSessions: false, includeSchedulerQueues: false })
      .then(data => {
        if (!controller.signal.aborted) {
          setEvents((data.events || []).map(event => revealNativeMcmCaseForm(event)));
          setIssues((data.reviewGenerationIssues || []).filter(issue => String(issue.learnerId) === learnerId));
        }
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Unable to load learner reviews.');
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [learnerId, reload]);

  const timelines = useMemo(() => coachLearnerTimeline(events, learnerId), [events, learnerId]);
  const items = timelines[category];
  const selected = items.find(item => item.id === selectedId) || items[0];
  const selectedRawEvent = selected ? events.find(event => String(event.learnerId || '') === learnerId
    && eventIdentity(event) === selected.id) : null;
  // The calendar projection strips the form id from this legacy booking.
  // Resolve the exact saved form again when selecting it, including View as.
  const selectedEvent = selectedRawEvent ? revealNativeMcmCaseForm(selectedRawEvent) : null;
  const selectedActions = selectedEvent ? reviewActionMatrix(selectedEvent) : null;
  const bookingAction = selectedActions?.schedule;
  const supportPlanWithoutTeams = Boolean(selectedEvent && isImportedPersonalSupportPlan(selectedEvent)
    && selectedEvent.status === 'in-progress'
    && !selectedEvent.meetingLink && !selectedEvent.graphWebLink);
  const showBooking = Boolean(bookingAction && selectedEvent
    && (selectedEvent.eventKey || selectedEvent.reviewSource === 'aptem' || selectedEvent.aptemReviewId));
  const canOpenBooking = showBooking && !viewingAsCoach;
  const importedFormId = selectedEvent && (selectedEvent.reviewSource === 'aptem' || selectedEvent.aptemReviewId)
    ? selectedEvent.formEventKey || eventIdentity(selectedEvent) : null;
  const directFormId = selectedEvent?.reviewInstanceId || importedFormId;
  const canOpenForm = Boolean(selectedActions?.viewForm && (!viewingAsCoach || directFormId));
  const joinEvent = selectedEvent ? normalizeResolvedReview(selectedEvent) : null;
  const canJoin = Boolean(joinEvent && selected?.scheduledDate && selected.scheduledTime
    && ['scheduled', 'in-progress'].includes(joinEvent.status) && (joinEvent.meetingLink || joinEvent.graphWebLink));
  const returnTo = `${location.pathname}${location.search}`;
  const joinMeeting = useImportedMeetingJoin({
    contextKey: `${learnerId}:${viewingAsCoach}`, readOnly: viewingAsCoach,
    onError: setNavigationError,
    onStarted: joined => {
      const currentEvent = events.find(event => eventIdentity(event) === (joined.eventKey || joined.id));
      if (!currentEvent) return;
      const updated: CoachCalendarEvent = { ...currentEvent, status: 'in-progress' };
      setEvents(current => current.map(event => eventIdentity(event) === eventIdentity(updated)
        ? { ...event, status: 'in-progress' } : event));
      onEventUpdated(updated);
    },
  });

  const openDetails = () => {
    if (!selectedEvent) return;
    const detailPath = category === 'mcr' ? '/coach/meetings'
      : category === 'progress-review' ? '/coach/progress-reviews' : '/coach/reviews';
    navigate(`${detailPath}/${encodeURIComponent(eventIdentity(selectedEvent))}`, { state: { returnTo } });
  };
  const openForm = async () => {
    if (!selectedEvent || !canOpenForm || openingForm) return;
    setOpeningForm(true);
    setNavigationError(null);
    try {
      const instanceId = directFormId || (await openReviewInstanceForEvent(eventIdentity(selectedEvent))).instanceId;
      navigate(reviewInstancePath(instanceId), { state: reviewInstanceRouteState(selectedEvent, returnTo) });
    } catch (cause) {
      setNavigationError(cause instanceof Error ? cause.message : 'Unable to open this review form.');
    } finally {
      setOpeningForm(false);
    }
  };
  const currentCategory = categories.find(item => item.id === category)!;
  const plannedMonth = monthLabel(selected?.plannedDate || null);
  const bookedMonth = monthLabel(selected?.scheduledDate || null);
  const imported = selectedEvent?.reviewSource === 'aptem' || Boolean(selectedEvent?.aptemReviewId);
  const appointmentLabel = selected?.scheduledDate && selectedEvent?.syncState && selectedEvent.syncState !== 'synced'
    ? 'Saved meeting time' : 'LMS booked meeting · UK time';
  const meetingCoach = (imported ? selectedEvent?.reviewerName?.trim() : null)
    || (selectedEvent as (CoachCalendarEvent & { coachName?: string }) | null)?.coachName?.trim()
    || selectedEvent?.ownerName?.trim() || selectedEvent?.reviewerName?.trim() || 'To be confirmed';
  const bookedInAnotherMonth = Boolean(selected?.plannedDate && selected?.scheduledDate
    && selected.plannedDate.slice(0, 7) !== selected.scheduledDate.slice(0, 7));

  useEffect(() => {
    if (!revealSelection || !selected) return;
    const frame = window.requestAnimationFrame(() => {
      const body = bodyRef.current;
      const details = detailsRef.current;
      if (!body || !details) return;
      const bodyBounds = body.getBoundingClientRect();
      const detailsBounds = details.getBoundingClientRect();
      const overflow = detailsBounds.bottom - bodyBounds.bottom + 12;
      if (overflow > 0) body.scrollTo({ top: body.scrollTop + overflow, behavior: 'smooth' });
      else if (detailsBounds.top < bodyBounds.top) body.scrollTo({
        top: Math.max(0, body.scrollTop + detailsBounds.top - bodyBounds.top - 12), behavior: 'smooth',
      });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [revealSelection, selected]);
  const savedBooking = (updated: CoachCalendarEvent, notice?: string, keepOpen = false) => {
    const normalized = normalizeResolvedReview(updated);
    setEvents(current => current.map(event => eventIdentity(event) === eventIdentity(bookingEvent || normalized)
      ? normalized : event));
    onEventUpdated(normalized, notice);
    setBookingNotice(notice || 'Review booking saved.');
    if (!keepOpen) {
      setBookingEvent(null);
      setReload(value => value + 1);
    }
  };
  const bookingLabel = bookingEvent && (reviewCategory(bookingEvent) === 'mcr' ? 'Monthly Coaching Meeting'
    : reviewCategory(bookingEvent) === 'progress-review' ? 'Progress Review'
      : bookingEvent.importedReviewType || 'Review');
  return <>{createPortal(<dialog ref={dialogRef} className={styles.dialog} aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); onClose(); }}>
    <div className={styles.content}>
      <header className={styles.header}>
        <div><h2 id={titleId}>Review timeline for {learnerName}</h2><p>Planned order across the programme. A marker shows the booked date when there is one.</p></div>
        <button type="button" className={styles.close} onClick={onClose} aria-label="Close review timeline">×</button>
      </header>
      <div ref={bodyRef} className={styles.body}>
        <div className={styles.toolbar}>
          <div className={styles.categories} role="group" aria-label="Review type">
            {categories.map(item =>
              <button key={item.id} type="button" aria-pressed={category === item.id} onClick={() => { setCategory(item.id); setSelectedId(''); setBookingNotice(null); setNavigationError(null); setRevealSelection(value => value + 1); }}>
                {item.label} <span>{loading ? '…' : timelines[item.id].length}</span>
              </button>)}
          </div>
          <button type="button" className={styles.refresh} onClick={() => setReload(value => value + 1)} disabled={loading}>Refresh</button>
        </div>
        {loading ? <p role="status" className={styles.message}>Loading current reviews…</p>
          : error ? <p role="alert" className={styles.error}>Could not load the latest reviews: {error}</p>
            : items.length ? <>
              {issues.length > 0 && <p role="status" className={styles.message}>Some planned reviews could not be loaded for this learner. Available meetings are shown.</p>}
              <ProgrammeReviewTimeline label={currentCategory.timelineLabel} items={items} activeId={selected?.id || null}
                showStatus onSelect={id => { setSelectedId(id); setBookingNotice(null); setNavigationError(null); setRevealSelection(value => value + 1); }} scrollToActive eyebrow="LEARNER PROGRAMME JOURNEY" />
              {selected && <section ref={detailsRef} className={styles.details} aria-label="Selected review details" aria-live="polite">
                <div className={styles.detailsHeading}>
                  <strong>{selected.title}{selected.sequence != null ? ` · ${currentCategory.id === 'mcr' ? 'MCM' : 'Review'} ${selected.sequence}` : ''}</strong>
                  <span className={styles.status} data-status={selected.status}>{statusLabels[selected.status]}</span>
                </div>
                {selected.topic && <p className={styles.extraDetail}>{selected.topic}</p>}
                <div className={styles.dateGrid}>
                  <div className={styles.dateField}><span>Planned month</span><strong>{plannedMonth}</strong></div>
                  <div className={styles.dateField}><span>{imported ? 'Original target date' : 'Planned date'}</span><strong>{selected.plannedDate ? dateLabel(selected.plannedDate) : 'Date to confirm'}</strong><span>From {imported ? 'Aptem' : 'LMS'}</span></div>
                  <div className={styles.dateField}><span>{appointmentLabel}</span><strong>{selected.scheduledDate
                    ? `${dateLabel(selected.scheduledDate)}${selected.scheduledTime ? ` · ${selected.scheduledTime.slice(0, 5)}` : ''}${selectedEvent?.durationMinutes ? ` · ${selectedEvent.durationMinutes} min` : ''}`
                    : imported ? 'No LMS booking recorded' : 'Not booked'}</strong></div>
                  {selectedEvent?.status === 'completed' && <div className={styles.dateField}><span>Review completed</span><strong>{completedDateLabel(selectedEvent.reviewCompletedAt)}</strong></div>}
                </div>
                {bookedInAnotherMonth && <p className={styles.contextNote}>Booked in {bookedMonth}; this review still belongs to the {plannedMonth} plan.</p>}
                {selectedEvent && <p className={styles.extraDetail}>Meeting coach: {meetingCoach}</p>}
                {supportPlanWithoutTeams && <p role="status" className={styles.contextNote}>Imported from Aptem. No confirmed Teams meeting link is available for this Personal Support Plan.</p>}
                {(selectedEvent?.syncWarning || selectedEvent?.syncState === 'failed' || selectedEvent?.syncState === 'reconciliation')
                  && <p role="status" className={styles.syncWarning}>Meeting sync needs attention{selectedEvent.syncWarning ? `: ${selectedEvent.syncWarning}` : '.'}</p>}
                {canOpenBooking && bookingAction === 'Schedule' && <p className={styles.nextStep}>Next step: choose a date and time for this review.</p>}
                {showBooking && viewingAsCoach && <p id={bookingReadOnlyId} role="note" className={styles.bookingReadOnly}>
                  Admin View as is read-only. The assigned coach can book this review from their own account.
                </p>}
                {navigationError && <p role="alert" className={styles.navigationError}>{navigationError}</p>}
                {selectedEvent && <div className={styles.actions}>
                  <button type="button" className={styles.detailsButton} onClick={openDetails}>View details</button>
                  {canOpenForm && <button type="button" className={styles.formButton} onClick={() => { void openForm(); }} disabled={openingForm}>
                    {openingForm ? 'Opening form…' : 'View form'}
                  </button>}
                  {showBooking && <button type="button" className={styles.book} disabled={viewingAsCoach}
                    aria-describedby={viewingAsCoach ? bookingReadOnlyId : undefined}
                    onClick={() => { setBookingNotice(null); setBookingEvent(selectedEvent); }}>
                    {bookingAction === 'Reschedule' ? 'Reschedule review' : 'Book review'}
                  </button>}
                  {canJoin && joinEvent && <button type="button" className={styles.formButton} onClick={() => joinMeeting(joinEvent)}>
                    Join Teams
                  </button>}
                </div>}
              </section>}
              {bookingNotice && <p role="status" className={styles.message}>{bookingNotice}</p>}
            </> : <>
              {issues.length > 0 && <p role="status" className={styles.message}>Some planned reviews could not be loaded for this learner.</p>}
              <p className={styles.message}>No {currentCategory.label.toLowerCase()} found for this learner.</p>
            </>}
      </div>
    </div>
  </dialog>, document.body)}
    {bookingEvent && (bookingEvent.reviewSource === 'aptem' || bookingEvent.aptemReviewId)
      ? <ImportedReviewBookingDialog key={eventIdentity(bookingEvent)} event={bookingEvent} viewingAsCoach={viewingAsCoach}
          onClose={() => setBookingEvent(null)}
          onSaved={(updated, notice, options) => savedBooking(updated, notice, Boolean(options?.keepOpen))} />
      : bookingEvent && <CoachNextReviewBookingDialog key={eventIdentity(bookingEvent)} event={bookingEvent}
          heading={`${reviewActionMatrix(bookingEvent).schedule === 'Reschedule' ? 'Reschedule' : 'Schedule'} ${bookingLabel}`}
          onClose={() => setBookingEvent(null)}
          onBooked={(updated, warning) => savedBooking(updated, warning)} />}
  </>;
}
