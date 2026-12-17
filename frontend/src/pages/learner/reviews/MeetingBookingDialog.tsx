import { GuidanceScreenRegistration } from '@/features/studio/ai/GuidanceProvider';
import { useExplicitDialogDismissal } from '@/components/feature/DialogDismissalPolicy';
import { Component, useEffect, useId, useRef, useState, type ErrorInfo, type FormEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router-dom';
import { AppIcon } from '@/components/feature/AppIcon';
import type { LearnerKind } from '@/api/learnerDetail';
import type { MeetingAttendance } from '@/api/meetingAttendance';
import {
  bookLearnerCalendarSession, fetchCalendarConnections, fetchLearnerCalendarEvents, fetchPersonalCalendarAvailability,
  fetchReviewSlots, rescheduleLearnerCalendarSession, ukOffsetForDate, type BookingCalendarRules, type BookSessionResponse,
  type CalendarBusySlot, type LearnerCalendarEvent, type PersonalCalendarConnection,
} from '@/api/learnerCalendar';
import { bookingDateRestrictionMessage, bookingInstant, bookingToday, firstAvailableBookingDate, isoDate, parseBookingDay } from './bookingDates';
import { aptemBookingSnapshot, editableBookingNotes, isAptemReview, occupiesBookingSlot } from './meetingBooking';
import ProgrammeReviewTimeline, { type TimelineReview } from './ProgrammeReviewTimeline';
import styles from './meetingBooking.module.css';

/** A list card supplies identity and optional initial values. The dialog
 * resolves the full authorized calendar event before allowing a booking. */
export type MeetingBookingSession = Pick<LearnerCalendarEvent, 'id' | 'eventKey' | 'source'> & Partial<LearnerCalendarEvent>;
export type MeetingBookingJourney = { currentId: string; items: TimelineReview[]; sessions: LearnerCalendarEvent[] };

/** Scoped booking transport: employer clients expose only the selected review. */
export interface MeetingBookingClient {
  calendar: typeof fetchLearnerCalendarEvents;
  slots: typeof fetchReviewSlots;
  book: typeof bookLearnerCalendarSession;
}

type Props = {
  session: MeetingBookingSession;
  title: string;
  learner: { kind: LearnerKind; id: string };
  rules: BookingCalendarRules | null;
  attendance?: MeetingAttendance;
  journey?: MeetingBookingJourney;
  onSwitchJourneySession?: (id: string) => void;
  onClose: () => void;
  onBooked: (response: BookSessionResponse) => void;
  bookingClient?: MeetingBookingClient;
  /** Optional embedding presentation; canonical booking transport is unchanged. */
  coachName?: string;
  calendarHref?: string;
};

function bookingBounds(date: string, time: string, durationMinutes: number) {
  const start = parseBookingDay(date) ? bookingInstant(date, time) : NaN;
  return Number.isFinite(start) ? { start, end: start + durationMinutes * 60_000 } : null;
}

function overlaps(start: number, end: number, otherStart: number, otherEnd: number) {
  return start < otherEnd && end > otherStart;
}

function bookingDayLabel(value: string) {
  const day = parseBookingDay(value);
  return day ? new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
    .format(new Date(`${value}T12:00:00Z`)) : value;
}

function nextBookableDays(value: string, rules: BookingCalendarRules | null, count = 5) {
  const day = parseBookingDay(value);
  if (!day) return [];
  const dates: string[] = [];
  for (let checked = 0; checked < 21 && dates.length < count; checked++) {
    day.setDate(day.getDate() + 1);
    const candidate = isoDate(day);
    if (!bookingDateRestrictionMessage(candidate, rules)) dates.push(candidate);
  }
  return dates;
}

function hasExistingBooking(session: MeetingBookingSession, attendance?: MeetingAttendance) {
  return occupiesBookingSlot(session)
    && Boolean(session.calendarEventKey || attendance?.calendarEventKey || !session.eventKey.startsWith('imported-review:'));
}

/** Keeps a failure inside the booking form from taking the whole page down
 * (RouteErrorBoundary would otherwise replace the page). Mirrors that
 * boundary's pattern; the fallback is an inline dialog the learner can close. */
class BookingFormBoundary extends Component<{ children: ReactNode; onClose: () => void }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('Unhandled error in the meeting booking form', error, info.componentStack);
  }

  render() {
    return this.state.failed ? <BookingFormFailure onClose={this.props.onClose} /> : this.props.children;
  }
}

function BookingFormFailure({ onClose }: { onClose: () => void }) {
  const explicitDismissal = useExplicitDialogDismissal();
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const element = dialog.current!;
    const previousOverflow = document.body.style.overflow;
    if (!element.open) element.showModal();
    document.body.style.overflow = 'hidden';
    return () => {
      element.close();
      document.body.style.overflow = previousOverflow;
    };
  }, []);
  return createPortal(<dialog ref={dialog} aria-labelledby={titleId} className={styles.dialog}
    onCancel={event => { event.preventDefault(); if (!explicitDismissal) onClose(); }}>
    <header className={styles.header}>
      <div><p className={styles.eyebrow}>Meeting booking</p><h2 id={titleId}>Booking form unavailable</h2></div>
      <button type="button" data-studio-guide="booking-close" aria-label="Close booking dialog" className={styles.close} onClick={onClose}><AppIcon className="ri-close-line" /></button>
    </header>
    <p role="alert" className={styles.error}>Something went wrong in the booking form. Close this window and refresh the page to check your meeting before trying again.</p>
    <footer className={styles.footer}>{!explicitDismissal && <button type="button" onClick={onClose}>Close</button>}</footer>
  </dialog>, document.body);
}

/** The compact Book session form shared by the two meeting lists. */
export default function MeetingBookingDialog(props: Props) {
  return <BookingFormBoundary onClose={props.onClose}><MeetingBookingForm {...props} /></BookingFormBoundary>;
}

function MeetingBookingForm({ session, title, learner, rules, attendance, journey, onSwitchJourneySession, onClose, onBooked, bookingClient, coachName, calendarHref: embeddedCalendarHref }: Props) {
  const explicitDismissal = useExplicitDialogDismissal();
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const descriptionId = useId();
  const coachAvailabilityMessageId = useId();
  const dateInput = useRef<HTMLInputElement>(null);
  const nearbyAbort = useRef<AbortController | null>(null);
  // Background list refreshes must not reset a day/time the learner is editing.
  const [initialBooking] = useState({ session, rules, attendance });
  const [target, setTarget] = useState<LearnerCalendarEvent | null>(null);
  const [calendarRules, setCalendarRules] = useState(rules);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [revision, setRevision] = useState(0);
  const [date, setDate] = useState(hasExistingBooking(session, attendance) ? session.scheduledDate! : firstAvailableBookingDate(session.scheduledDate || session.targetDate || session.date, rules));
  const [time, setTime] = useState(session.scheduledTime || '09:00');
  const [duration, setDuration] = useState(String(hasExistingBooking(session, attendance) ? session.durationMinutes || 60 : 60));
  const [notes, setNotes] = useState(editableBookingNotes(session));
  const [calendarEvents, setCalendarEvents] = useState<LearnerCalendarEvent[]>([]);
  const [connections, setConnections] = useState<PersonalCalendarConnection[]>([]);
  const [busySlots, setBusySlots] = useState<CalendarBusySlot[]>([]);
  const [availabilityLoading, setAvailabilityLoading] = useState(false);
  const [availabilityError, setAvailabilityError] = useState('');
  const [coachSlots, setCoachSlots] = useState<string[]>([]);
  const [coachCheckedFor, setCoachCheckedFor] = useState('');
  const [coachAvailabilityLoading, setCoachAvailabilityLoading] = useState(false);
  const [coachAvailabilityError, setCoachAvailabilityError] = useState('');
  const [nearbyDates, setNearbyDates] = useState<string[]>([]);
  const [nearbyState, setNearbyState] = useState<'idle' | 'loading' | 'ready' | 'empty' | 'error'>('idle');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [pendingSwitchId, setPendingSwitchId] = useState<string | null>(null);
  const submitting = useRef(false);
  const edited = useRef({ date: false, time: false, duration: false, notes: false });
  const mounted = useRef(false);
  const monthly = session.source === 'mcr';
  const curriculumReview = session.source === 'review';
  const reviewBooking = monthly || curriculumReview || session.source === 'progress-review';
  const meetingType = monthly ? 'monthly coaching' : curriculumReview ? 'review' : 'progress review';
  const rescheduling = Boolean(target && hasExistingBooking(target, attendance));
  const isExisting = target ? rescheduling : hasExistingBooking(session, attendance);
  const dateRestriction = (!date && !loading ? 'No permitted date is available in the supported booking calendar. Choose a supported date or contact your programme team.' : '') || bookingDateRestrictionMessage(date, calendarRules);
  const coachAvailabilityKey = `${target?.eventKey || ''}|${date}|${duration}|${rescheduling}`;

  useEffect(() => {
    mounted.current = true;
    const element = dialog.current!;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const previousOverflow = document.body.style.overflow;
    element.showModal();
    document.body.style.overflow = 'hidden';
    return () => {
      mounted.current = false;
      element.close();
      document.body.style.overflow = previousOverflow;
      if (previousFocus?.isConnected) previousFocus.focus();
      nearbyAbort.current?.abort();
    };
  }, []);

  useEffect(() => {
    const { session, rules, attendance } = initialBooking;
    let cancelled = false;
    setLoading(true);
    setLoadError('');
    void Promise.all([
      (bookingClient?.calendar || fetchLearnerCalendarEvents)(learner.kind, learner.id, { revalidate: true }),
      bookingClient ? Promise.resolve({ connections: [] }) : fetchCalendarConnections(learner.kind, learner.id).catch(() => ({ connections: [] })),
    ]).then(([calendar, calendarConnections]) => {
      if (cancelled) return;
      const reviewId = session.importedReview?.id || session.reviewId;
      const allowedTypes = session.source === 'mcr' ? ['monthly coaching meeting', 'monthly coaching', 'mcm'] : ['progress review', 'progress review (+ skills radar)'];
      if (session.importedReview && !allowedTypes.includes(session.importedReview.type.trim().toLowerCase())) {
        throw new Error('Choose a Monthly Coaching Meeting or Progress Review to schedule.');
      }
      const durableKey = session.calendarEventKey || attendance?.calendarEventKey || session.eventKey;
      // Resolve only this learner's exact booking. Dates are not identities.
      const candidates = calendar.events.filter(event => event.source === session.source);
      const saved = candidates.find(event => event.eventKey === durableKey || event.calendarEventKey === durableKey)
        || candidates.find(event => Boolean(reviewId && event.reviewId === reviewId));
      if (!saved) throw new Error('This meeting is no longer available. Close this window and refresh the page.');
      if (saved && !['scheduled', 'not-scheduled'].includes(saved.status)) {
        throw new Error('This meeting can no longer be scheduled. Close this window and refresh the page.');
      }
      const resolved = saved;
      if (bookingClient && hasExistingBooking(resolved)) {
        throw new Error('This review already has a booking. Close this window and refresh the meeting list.');
      }
      const nextRules = calendar.bookingCalendar || rules;
      setTarget(resolved);
      setCalendarRules(nextRules);
      setCalendarEvents(calendar.events);
      setConnections(Array.isArray(calendarConnections?.connections) ? calendarConnections.connections : []);
      if (!edited.current.date) setDate(hasExistingBooking(resolved, attendance) ? resolved.scheduledDate! : firstAvailableBookingDate(resolved.scheduledDate || resolved.targetDate || resolved.date, nextRules));
      if (!edited.current.time) setTime(resolved.scheduledTime || '09:00');
      if (!edited.current.duration) setDuration(String(hasExistingBooking(resolved, attendance) ? resolved.durationMinutes || 60 : 60));
      if (!edited.current.notes) setNotes(editableBookingNotes(resolved));
    }).catch(reason => {
      if (!cancelled) setLoadError(reason instanceof Error ? reason.message : 'Could not load this booking. Please try again.');
    }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [learner.kind, learner.id, initialBooking, revision, bookingClient]);

  useEffect(() => {
    // An unparseable day (e.g. a five-digit year typed into the date field)
    // has no instant; `toISOString()` would throw and blank the page. The
    // inline date restriction already tells the learner to fix it.
    const day = parseBookingDay(date);
    if (!connections.length || !day) {
      setBusySlots([]);
      setAvailabilityError('');
      return;
    }
    const nextDay = new Date(Date.parse(`${date}T00:00:00Z`) + 86_400_000).toISOString().slice(0, 10);
    const start = new Date(bookingInstant(date, '00:00')).toISOString();
    const end = new Date(bookingInstant(nextDay, '00:00')).toISOString();
    let cancelled = false;
    setAvailabilityLoading(true);
    setAvailabilityError('');
    void fetchPersonalCalendarAvailability(learner.kind, learner.id, start, end)
      .then(result => {
        if (cancelled) return;
        setBusySlots(Array.isArray(result?.busy) ? result.busy : []);
        if (!Array.isArray(result?.busy) || result.errors?.length) setAvailabilityError('Some connected calendars could not be checked. The server will check again before booking.');
      })
      .catch(() => {
        if (!cancelled) {
          setBusySlots([]);
          setAvailabilityError('Calendar availability could not be refreshed. The server will check again before booking.');
        }
      })
      .finally(() => { if (!cancelled) setAvailabilityLoading(false); });
    return () => { cancelled = true; };
  }, [connections.length, date, learner.kind, learner.id]);

  useEffect(() => {
    let cancelled = false;
    nearbyAbort.current?.abort();
    nearbyAbort.current = null;
    setNearbyDates([]);
    setNearbyState('idle');
    setCoachSlots([]);
    setCoachCheckedFor('');
    setCoachAvailabilityError('');
    if (!reviewBooking || !target || !parseBookingDay(date) || dateRestriction) {
      setCoachAvailabilityLoading(false);
      return;
    }
    const requestedDuration = Number(duration);
    const eventKey = rescheduling
      ? target.calendarEventKey || attendance?.calendarEventKey || target.eventKey
      : undefined;
    const controller = new AbortController();
    setCoachAvailabilityLoading(true);
    void (bookingClient?.slots || fetchReviewSlots)(learner.kind, learner.id, date, requestedDuration, {
      excludeEventKey: eventKey, signal: controller.signal,
    }).then(times => {
      if (!cancelled) {
        setCoachSlots(times);
        setCoachCheckedFor(coachAvailabilityKey);
        setTime(current => times.includes(current) ? current : '');
      }
    }).catch(reason => {
      if (!cancelled) setCoachAvailabilityError(reason instanceof Error
        ? reason.message : 'Coach availability could not be confirmed. Retry before booking.');
    }).finally(() => {
      if (!cancelled) setCoachAvailabilityLoading(false);
    });
    return () => { cancelled = true; controller.abort(); };
  }, [reviewBooking, target, date, dateRestriction, duration, rescheduling, session, attendance, monthly, learner.kind, learner.id, revision, bookingClient, coachAvailabilityKey]);

  const requested = bookingBounds(date, time, Number(duration));
  const lmsConflict = requested ? calendarEvents.find(event => {
    if (event.eventKey === target?.eventKey || event.id === target?.id || !occupiesBookingSlot(event) || !event.scheduledDate || !event.scheduledTime) return false;
    const existing = bookingBounds(event.scheduledDate, event.scheduledTime, event.durationMinutes || 60);
    return existing ? overlaps(requested.start, requested.end, existing.start, existing.end) : false;
  }) : null;
  // Match the Calendar page/server exclusion: moving this appointment must
  // not conflict with its existing personal-calendar copy.
  const currentBooking = rescheduling && target?.scheduledDate && target.scheduledTime
    ? bookingBounds(target.scheduledDate, target.scheduledTime, target.durationMinutes || 60) : null;
  const personalConflict = requested ? busySlots.find(slot => {
    const start = Date.parse(slot.start), end = Date.parse(slot.end);
    if (currentBooking && start === currentBooking.start && end === currentBooking.end) return false;
    return Number.isFinite(start) && Number.isFinite(end) && overlaps(requested.start, requested.end, start, end);
  }) : null;
  const bookingConflict = lmsConflict || personalConflict;
  const reviewAvailabilityTimes = coachSlots.filter(slot => {
    const interval = bookingBounds(date, slot, Number(duration));
    if (!interval) return false;
    const learnerCalendarConflict = calendarEvents.some(event => {
      if (event.eventKey === target?.eventKey || event.id === target?.id || !occupiesBookingSlot(event) || !event.scheduledDate || !event.scheduledTime) return false;
      const existing = bookingBounds(event.scheduledDate, event.scheduledTime, event.durationMinutes || 60);
      return existing ? overlaps(interval.start, interval.end, existing.start, existing.end) : false;
    });
    const connectedCalendarConflict = busySlots.some(other => {
      const start = Date.parse(other.start), end = Date.parse(other.end);
      if (currentBooking && start === currentBooking.start && end === currentBooking.end) return false;
      return Number.isFinite(start) && Number.isFinite(end) && overlaps(interval.start, interval.end, start, end);
    });
    return !learnerCalendarConflict && !connectedCalendarConflict;
  });
  const noReviewTimes = Boolean(reviewBooking && target && date && !dateRestriction && !loading
    && !coachAvailabilityLoading && !coachAvailabilityError && coachCheckedFor === coachAvailabilityKey
    && !reviewAvailabilityTimes.length);

  async function findNearbyDates() {
    if (!noReviewTimes || !target || nearbyState === 'loading') return;
    const controller = new AbortController();
    nearbyAbort.current?.abort();
    nearbyAbort.current = controller;
    setNearbyDates([]);
    setNearbyState('loading');
    const found: string[] = [];
    const excludeEventKey = rescheduling
      ? target.calendarEventKey || attendance?.calendarEventKey || target.eventKey : undefined;
    try {
      for (const candidate of nextBookableDays(date, calendarRules)) {
        const times = await (bookingClient?.slots || fetchReviewSlots)(learner.kind, learner.id, candidate, Number(duration), {
          excludeEventKey, signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (times.length) found.push(candidate);
        if (found.length === 2) break;
      }
      if (!controller.signal.aborted) {
        setNearbyDates(found);
        setNearbyState(found.length ? 'ready' : 'empty');
      }
    } catch {
      if (!controller.signal.aborted) setNearbyState('error');
    } finally {
      if (nearbyAbort.current === controller) nearbyAbort.current = null;
    }
  }

  function selectDate(value: string) {
    edited.current.date = true;
    setDate(value);
    setTime('');
    setError('');
  }

  function close() { if (!submitting.current) onClose(); }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current || loading || availabilityLoading || coachAvailabilityLoading || loadError
      || (reviewBooking && (coachAvailabilityError || !reviewAvailabilityTimes.includes(time)))
      || (reviewBooking && connections.length > 0 && availabilityError)
      || bookingConflict || !target || !date || !time) return;
    if (dateRestriction) { setError(dateRestriction); return; }
    submitting.current = true;
    setSaving(true);
    setError('');
    try {
      const reviewId = session.importedReview?.id || target.reviewId;
      const eventKey = target.calendarEventKey || attendance?.calendarEventKey || target.eventKey;
      // An imported review may have a scheduled date before its first LMS
      // booking. Only a durable calendar key can be sent to reschedule.
      const update = rescheduling;
      const imported = isAptemReview(target);
      const input = {
        scheduledDate: date,
        scheduledTime: time,
        durationMinutes: Number(duration) || 60,
        notes: update && imported ? notes.trim() : notes.trim() || undefined,
        timezoneOffsetMinutes: ukOffsetForDate(date),
      };
      const response = update
        ? await rescheduleLearnerCalendarSession(learner.kind, learner.id, {
          ...input, eventKey, reviewId,
          ...(imported ? { expectedBooking: aptemBookingSnapshot(target) } : {}),
        })
        : await (bookingClient?.book || bookLearnerCalendarSession)(learner.kind, learner.id, {
          ...input, sessionType: monthly ? 'mcr' : curriculumReview ? 'review' : 'progress-review',
          eventKey: reviewId ? undefined : eventKey, reviewId,
          assignmentMonth: reviewId ? target.assignmentMonth || (session.targetDate || session.date || date).slice(0, 7) : undefined,
        });
      if (mounted.current) onBooked(response);
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : 'Could not save this booking. Please try again.');
    } finally {
      submitting.current = false;
      if (mounted.current) setSaving(false);
    }
  }

  const plannedDate = session.targetDate || session.date;
  const journeyCurrentIndex = journey?.items.findIndex(item => item.id === journey.currentId) ?? -1;
  const journeyTargetIndex = journey?.items.findIndex(item => item.id === session.id) ?? -1;
  const bookingJourney = monthly && journey && journeyCurrentIndex >= 0 && journeyTargetIndex >= 0 ? journey : null;
  const currentNumber = bookingJourney?.items[journeyCurrentIndex]?.sequence ?? journeyCurrentIndex + 1;
  const targetNumber = bookingJourney?.items[journeyTargetIndex]?.sequence ?? journeyTargetIndex + 1;
  const switchJourneySession = (id: string) => {
    if (id === session.id) { setPendingSwitchId(null); return; }
    if (!onSwitchJourneySession || saving) return;
    if (Object.values(edited.current).some(Boolean)) setPendingSwitchId(id);
    else onSwitchJourneySession(id);
  };
  const sessionLabel = `${monthly ? `Monthly Coaching Meeting${bookingJourney ? ` (MCM ${targetNumber})` : ''}` : curriculumReview ? (session.reviewTypeName || session.title || 'Review') : 'Progress Review'}${plannedDate ? ` · ${new Date(`${plannedDate}T12:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })}` : ''}`;
  const calendarHref = embeddedCalendarHref || `/learner/calendar?kind=${encodeURIComponent(learner.kind)}&learner=${encodeURIComponent(learner.id)}&connect=calendar`;
  const canSubmit = !loading && !saving && !availabilityLoading && !coachAvailabilityLoading && !loadError
    && (!reviewBooking || (!coachAvailabilityError && reviewAvailabilityTimes.includes(time)
      && !(connections.length > 0 && availabilityError)))
    && !dateRestriction && !bookingConflict && Boolean(target && date && time);
  return createPortal(<dialog data-studio-guide="booking-dialog" ref={dialog} aria-labelledby={titleId} aria-describedby={descriptionId} className={`${styles.dialog}${bookingJourney ? ` ${styles.dialogWithJourney}` : ''}`}
    onCancel={event => { event.preventDefault(); if (!explicitDismissal) close(); }} onClick={event => { if (!explicitDismissal && event.target === event.currentTarget) close(); }}>
    <form onSubmit={submit} aria-busy={loading || saving}>
      <GuidanceScreenRegistration workflow={monthly ? 'book-mcm' : 'progress-reviews'} page="Coaching & Reviews" dialog="Meeting booking" host="booking-dialog" leave="booking-close" priority={100}
      step={loading ? 'Loading authorized meeting' : saving ? 'Saving your request' : canSubmit ? 'Review and confirm booking' : 'Choose date and available time'}
      state={loading || saving ? 'loading' : canSubmit ? 'available' : 'blocked'} next={loadError ? 'booking-close' : canSubmit ? 'booking-submit' : !date || dateRestriction ? 'booking-date' : 'booking-time'}
      errors={loadError || error || availabilityError || coachAvailabilityError ? ['Booking could not be verified. Review the validation message in the form.'] : []}
      actions={[{ target: 'booking-date', label: 'Date', instruction: 'Choose a permitted date. The form checks coach availability and booking restrictions.', required: true },
        { target: 'booking-time', label: 'Time', instruction: 'Choose a time offered by the existing availability check.', required: true },
        { target: 'booking-duration', label: 'Duration', instruction: 'Review the duration before confirming.', required: true },
        { target: 'booking-submit', label: isExisting ? 'Save new time' : 'Book session', enabled: canSubmit, instruction: 'Review the date, time and duration. Select the booking button yourself only when you want to send the request.' },
        { target: 'booking-close', label: 'Close booking dialog', instruction: 'Close this dialog and review the page message before retrying.' }]} />
    <header className={styles.header}>
        <div><p className={styles.eyebrow}>{monthly ? 'Monthly coaching booking' : curriculumReview ? 'Curriculum review booking' : 'Progress review booking'}</p>
          <h2 id={titleId}>{bookingJourney ? `${isExisting ? 'Reschedule' : 'Book'} MCM ${targetNumber}` : `${isExisting ? 'Reschedule' : 'Book'} ${meetingType}`}</h2>
          <p id={descriptionId} className={styles.description}>{bookingJourney ? 'Choose a date and time for your next coaching meeting.' : `Choose the day and time for ${title}.`}</p>
          {coachName && <p className={styles.description}>Assigned coach: {coachName}</p>}</div>
        <button type="button" data-studio-guide="booking-close" aria-label="Close booking dialog" className={styles.close} onClick={close} disabled={saving}><AppIcon className="ri-close-line" /></button>
      </header>
      <div className={bookingJourney ? styles.bookingLayout : undefined}>
        {bookingJourney && <aside className={styles.journey} aria-label="Monthly coaching journey">
          <div className={styles.journeySummary}>
            <span><small>Current review</small><strong>MCM {currentNumber}</strong></span>
            <span className={styles.journeyArrow} aria-hidden="true">→</span>
            <span><small>Selected meeting</small><strong>MCM {targetNumber}</strong></span>
          </div>
          {pendingSwitchId && <div className={styles.switchPrompt} role="alert">
            <p>Changing meetings will clear the date, time, duration and notes entered here.</p>
            <div><button type="button" onClick={() => setPendingSwitchId(null)}>Keep editing</button>
              <button type="button" onClick={() => onSwitchJourneySession?.(pendingSwitchId)}>Switch meeting</button></div>
          </div>}
          <ProgrammeReviewTimeline label="Monthly coaching" items={bookingJourney.items} activeId={bookingJourney.currentId} targetId={session.id} targetLabel="Selected" onSelect={onSwitchJourneySession ? switchJourneySession : undefined} showStatus scrollToActive compact />
        </aside>}
        <div className={bookingJourney ? styles.bookingDetails : undefined}>
      {bookingJourney ? <div className={styles.sessionSummary} role="group" aria-label="Selected meeting">
        <span>{isExisting ? 'Meeting to reschedule' : 'Session to book'}</span><strong>Monthly Coaching Meeting · MCM {targetNumber}</strong>
        {plannedDate && <small>Planned for {new Date(`${plannedDate}T12:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })}</small>}
      </div> : <label className={styles.session}>Session<select aria-label="Session" value={session.id} onChange={() => undefined} disabled={saving}>
        <option value={session.id}>{sessionLabel}</option>
      </select></label>}
      {rescheduling && target && <p role="note" className={styles.description}>Current booking: {target.scheduledDate} at {target.scheduledTime} UK time · {target.durationMinutes || 60} minutes. Select an available replacement below.</p>}
      <div className={styles.fields}>
        <label>Date<input ref={dateInput} data-studio-guide="booking-date" aria-label="Day" type="date" required min={bookingToday()} value={date} disabled={saving || Boolean(loadError)} onChange={event => selectDate(event.target.value)} /></label>
        {reviewBooking ? <label>Time (UK time · Europe/London)
          <span className={styles.timeControl} data-state={coachAvailabilityLoading ? 'loading' : coachAvailabilityError ? 'error' : noReviewTimes ? 'empty' : undefined}>
            <select data-studio-guide="booking-time" aria-label="Time" aria-describedby={coachAvailabilityLoading || coachAvailabilityError || noReviewTimes ? coachAvailabilityMessageId : undefined} required value={time} disabled={saving || Boolean(loadError) || coachAvailabilityLoading || Boolean(coachAvailabilityError) || Boolean(connections.length && availabilityError) || !reviewAvailabilityTimes.length} onChange={event => { edited.current.time = true; setTime(event.target.value); setError(''); }}>
              <option value="">{coachAvailabilityLoading ? 'Checking times…' : coachAvailabilityError ? 'Could not load times' : noReviewTimes ? 'No free times' : 'Select an available time'}</option>
              {reviewAvailabilityTimes.map(value => <option key={value} value={value}>{value}</option>)}
            </select>
            {(coachAvailabilityLoading || coachAvailabilityError || noReviewTimes) && <span className={styles.timeIcon} aria-hidden="true">
              <AppIcon className={coachAvailabilityLoading ? 'ri-loader-4-line' : coachAvailabilityError ? 'ri-error-warning-line' : 'ri-time-line'} />
            </span>}
          </span>
        </label> : <label>Time<input data-studio-guide="booking-time" type="time" required value={time} disabled={saving || Boolean(loadError)} onChange={event => { edited.current.time = true; setTime(event.target.value); setError(''); }} /></label>}
      </div>
      {reviewBooking && coachAvailabilityLoading && <div id={coachAvailabilityMessageId} role="status" className={`${styles.availabilityCard} ${styles.availabilityLoading}`}>
        <AppIcon className="ri-loader-4-line" /><p>Checking your coach's times for this date…</p>
      </div>}
      {reviewBooking && coachAvailabilityError && <div id={coachAvailabilityMessageId} role="alert" className={`${styles.availabilityCard} ${styles.availabilityFailure}`}>
        <AppIcon className="ri-error-warning-line" />
        <div><strong>We couldn't check coach availability</strong><p>{coachAvailabilityError}</p>
          <button type="button" onClick={() => setRevision(value => value + 1)}>Try again</button></div>
      </div>}
      {noReviewTimes && <div id={coachAvailabilityMessageId} role="status" className={`${styles.availabilityCard} ${styles.availabilityEmpty}`}>
        <AppIcon className="ri-time-line" />
        <div><strong>No bookable times on {bookingDayLabel(date)}</strong>
          <p>{coachSlots.length ? 'No times fit both your calendar and your coach’s availability.' : 'Your coach has no free times for this date and duration.'} Choose another day to continue.</p>
          <div className={styles.availabilityActions}>
            <button type="button" onClick={() => dateInput.current?.focus()}>Change date</button>
            {nearbyState !== 'loading' && <button type="button" onClick={() => { void findNearbyDates(); }}>Find nearby dates</button>}
          </div>
          {nearbyState === 'loading' && <p className={styles.nearbyFeedback}>Checking up to five nearby bookable days…</p>}
          {nearbyState === 'ready' && <div className={styles.nearbyDates}>
            <span>Coach times found nearby. Select a day to check your availability:</span>
            <div>{nearbyDates.map(value => <button key={value} type="button" onClick={() => selectDate(value)}>{bookingDayLabel(value)}</button>)}</div>
          </div>}
          {nearbyState === 'empty' && <p className={styles.nearbyFeedback}>No nearby dates are available to suggest. Choose another supported date.</p>}
          {nearbyState === 'error' && <p className={styles.nearbyFeedback}>Nearby dates couldn't be checked. Choose a date or try the search again.</p>}
        </div>
      </div>}
      <p className={styles.description}>All booking times are UK time (Europe/London), including daylight saving time.</p>
      <div className={`${styles.calendarCheck} ${bookingConflict ? styles.calendarConflict : ''}`}>
        <AppIcon className="ri-calendar-line" />
        <div>
          {bookingConflict
            ? <p>This time conflicts with {lmsConflict ? `“${lmsConflict.title}”` : 'an event in your personal calendar'}.</p>
            : !connections.length
            ? bookingClient ? <p>The coach and learner calendars are checked before booking.</p> : <Link to={calendarHref}>Connect your personal calendar to prevent booking conflicts</Link>
            : availabilityLoading
              ? <p role="status">Checking your personal calendar…</p>
              : availabilityError && isAptemReview(target || session)
                ? <p>Personal calendar availability could not be confirmed.</p>
                : <p>This time is available in your calendar.</p>}
          {connections.length > 0 && <small>{connections.length} personal calendar{connections.length === 1 ? '' : 's'} connected</small>}
        </div>
      </div>
      <label className={styles.duration}>Duration
        <select data-studio-guide="booking-duration" aria-label="Duration" value={duration} disabled={saving || Boolean(loadError)} onChange={event => { edited.current.duration = true; setDuration(event.target.value); setTime(''); setError(''); }}>
          {[30, 45, 60, 90, 120].map(minutes => <option key={minutes} value={minutes}>{minutes < 60 ? `${minutes} minutes` : minutes === 60 ? '1 hour' : `${minutes / 60} hours`}</option>)}
          {![30, 45, 60, 90, 120].includes(Number(duration)) && <option value={duration}>{duration} minutes</option>}
        </select>
      </label>
      <label className={styles.notes}>What would you like to cover? <span>(optional)</span>
        <textarea maxLength={500} value={notes} disabled={saving || Boolean(loadError)} onChange={event => { edited.current.notes = true; setNotes(event.target.value); }} placeholder="Add anything your coach should know before the session…" />
        <small>{notes.length}/500</small>
      </label>
      {loadError && <p role="alert" className={styles.error}>{loadError} <button type="button" onClick={() => setRevision(value => value + 1)}>Try again</button></p>}
      {availabilityError && connections.length > 0 && reviewBooking && <p role="alert" className={styles.error}>{availabilityError} <button type="button" onClick={() => setRevision(value => value + 1)}>Retry calendar check</button></p>}
      {!loading && !loadError && (error || dateRestriction || availabilityError) && <p role="alert" className={styles.error}>{error || dateRestriction || availabilityError}</p>}
      {error.toLowerCase().includes('refresh') && isAptemReview(target || session) && <button type="button" disabled={saving || loading}
        onClick={() => { setError(''); setRevision(value => value + 1); }}>Refresh booking</button>}
      <footer className={styles.footer}>
        {!explicitDismissal && <button type="button" onClick={close} disabled={saving}>Cancel</button>}
        <button data-studio-guide="booking-submit" type="submit" aria-label={saving ? 'Saving' : isExisting ? 'Save new time' : 'Book session'} className={styles.primary} disabled={!canSubmit}>{saving ? 'Saving…' : isExisting ? 'Save new time' : 'Send request'}</button>
      </footer>
        </div>
      </div>
    </form>
  </dialog>, document.body);
}
