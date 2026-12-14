import { useEffect, useMemo, useState } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';
import { CalendarEventDialog } from '@/components/feature/CalendarEventDialog';
import { BookingOnlyNotice } from '@/components/feature/BookingOnlyNotice';
import { EmptyState } from '@/components/ui/EmptyState';
import type { DirectoryCoach } from '@/api/coachDirectory';
import { calendarHourRange, layoutCalendarDay, type CalendarItem } from './allCoachesCalendarLayout';
import styles from './AllCoachesCalendar.module.css';
import {
  type CoachCalendarEvent,
  eventDisplayDate,
  fetchAllCoachesCalendarEvents,
  formatTimeLabel,
  needsScheduling,
  parseLocalDate,
  statusLabel,
} from '@/pages/coach/shared/calendarEvents';

const HOUR_HEIGHT = 88;

const COACH_COLOURS = [
  { card: 'bg-primary-50/70', text: 'text-primary-700', border: '#ddd0f5', accent: '#8650c9' },
  { card: 'bg-emerald-50/70', text: 'text-emerald-700', border: '#b7e5d4', accent: '#16a079' },
  { card: 'bg-amber-50/70', text: 'text-amber-700', border: '#f4dfa6', accent: '#d89a17' },
  { card: 'bg-sky-50/70', text: 'text-sky-700', border: '#b9deed', accent: '#2190ba' },
  { card: 'bg-violet-50/70', text: 'text-violet-700', border: '#d9cdf4', accent: '#8b5bd4' },
  { card: 'bg-rose-50/70', text: 'text-rose-700', border: '#f1c5d2', accent: '#d65b83' },
] as const;

function isoDate(date: Date) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function startOfWeek(value: Date) {
  const date = new Date(value.getFullYear(), value.getMonth(), value.getDate());
  const day = date.getDay();
  date.setDate(date.getDate() + (day === 0 ? -6 : 1 - day));
  return date;
}

function weekDays(anchor: Date) {
  return Array.from({ length: 5 }, (_, index) => {
    const date = new Date(anchor);
    date.setDate(anchor.getDate() + index);
    return date;
  });
}

function coachLabel(coach: DirectoryCoach) {
  return coach.name.trim() || coach.email;
}

function eventTime(event: CoachCalendarEvent) {
  if (needsScheduling(event)) return 'Needs scheduling';
  return formatTimeLabel(event);
}

export function AllCoachesCalendar({
  coaches,
  onOpenCoach,
}: {
  coaches: DirectoryCoach[];
  onOpenCoach: (coach: DirectoryCoach, event: CoachCalendarEvent) => void;
}) {
  const [weekStart, setWeekStart] = useState(() => startOfWeek(new Date()));
  const [selectedCoach, setSelectedCoach] = useState('all');
  const [selectedEvent, setSelectedEvent] = useState<CalendarItem | null>(null);
  const [untimedDay, setUntimedDay] = useState<string | null>(null);
  const [events, setEvents] = useState<CalendarItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [failedCoaches, setFailedCoaches] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const days = useMemo(() => weekDays(weekStart), [weekStart]);
  const weekEnd = days[4];

  useEffect(() => {
    setSelectedEvent(null);
    setUntimedDay(null);
    setSelectedCoach(current => coaches.some(coach => coach.email === current) ? current : 'all');
    setEvents([]);
    if (!coaches.length) {
      setFailedCoaches([]);
      setError(null);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setFailedCoaches([]);
    setError(null);

    // Skip the effect discarded by StrictMode before starting a request.
    Promise.resolve().then(() => {
      if (controller.signal.aborted) return;
      return fetchAllCoachesCalendarEvents(controller.signal, {
        start: isoDate(weekStart),
        end: isoDate(weekEnd),
        coachEmails: coaches.map(coach => coach.email),
      });
    }).then(response => {
      if (!response || controller.signal.aborted) return;
      const coachByEmail = new Map(coaches.map(coach => [coach.email.trim().toLowerCase(), coach]));
      const nextEvents: CalendarItem[] = [];
      (response.calendars || []).forEach(calendar => {
        const coach = coachByEmail.get(calendar.email.trim().toLowerCase());
        if (!coach) return;
        nextEvents.push(...(calendar.events || []).map(event => ({ coach, event })));
      });
      setEvents(nextEvents);
      setFailedCoaches((response.missingCoaches || []).map(email => (
        coachByEmail.has(email.trim().toLowerCase())
          ? coachLabel(coachByEmail.get(email.trim().toLowerCase())!)
          : email
      )));
    }).catch(loadError => {
      if (controller.signal.aborted) return;
      setEvents([]);
      setError(loadError instanceof Error ? loadError.message : 'Unable to load the all-coaches calendar.');
    }).finally(() => {
      if (controller.signal.aborted) return;
      setLoading(false);
    });

    return () => controller.abort();
  }, [coaches, weekStart, weekEnd, reload]);

  const visibleEvents = useMemo(() => events
    .filter(item => selectedCoach === 'all' || item.coach.email === selectedCoach)
    .filter(item => Boolean(parseLocalDate(eventDisplayDate(item.event))))
    .sort((left, right) => {
      const dateDifference = (parseLocalDate(eventDisplayDate(left.event))?.getTime() || 0)
        - (parseLocalDate(eventDisplayDate(right.event))?.getTime() || 0);
      if (dateDifference) return dateDifference;
      return (left.event.scheduledTime || '99:99').localeCompare(right.event.scheduledTime || '99:99');
    }), [events, selectedCoach]);

  const eventsByDay = useMemo(() => {
    const grouped = new Map<string, CalendarItem[]>();
    days.forEach(day => grouped.set(isoDate(day), []));
    visibleEvents.forEach(item => grouped.get(eventDisplayDate(item.event).slice(0, 10))?.push(item));
    return grouped;
  }, [days, visibleEvents]);

  const dayLayouts = useMemo(() => days.map(day => ({
    day, key: isoDate(day), ...layoutCalendarDay(eventsByDay.get(isoDate(day)) || []),
  })), [days, eventsByDay]);
  const hourRange = calendarHourRange(dayLayouts.flatMap(day => day.timed));
  const hours = Array.from({ length: hourRange.end - hourRange.start }, (_, index) => hourRange.start + index);
  const gridHeight = hours.length * HOUR_HEIGHT;
  const hasUntimedEvents = dayLayouts.some(day => day.untimed.length > 0);
  const untimedSelection = dayLayouts.find(day => day.key === untimedDay);

  const colourByCoach = useMemo(() => new Map(coaches.map((coach, index) => [
    coach.email,
    COACH_COLOURS[index % COACH_COLOURS.length],
  ])), [coaches]);
  const colourForCoach = (coach: DirectoryCoach) => colourByCoach.get(coach.email) || COACH_COLOURS[0];
  const scheduledCount = visibleEvents.filter(item => !needsScheduling(item.event) && item.event.status !== 'cancelled').length;
  const needsScheduleCount = visibleEvents.filter(item => needsScheduling(item.event)).length;
  const activeCoachCount = new Set(visibleEvents.map(item => item.coach.email)).size;
  const today = isoDate(new Date());

  const moveWeek = (offset: number) => {
    setWeekStart(current => {
      const next = new Date(current);
      next.setDate(current.getDate() + offset * 7);
      return next;
    });
  };

  return (
    <section className="min-w-0 rounded-2xl border border-foreground-200/70 bg-background-50 shadow-sm">
      {untimedSelection && (
        <CalendarEventDialog
          title={`Time not set · ${untimedSelection.day.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'short' })}`}
          onClose={() => setUntimedDay(null)}
        >
          <div className={styles.list}>
            {untimedSelection.untimed.map((item, index) => (
              <button key={`${item.coach.email}-${item.event.eventKey || item.event.id}-${index}`}
                type="button" className={`${styles.listEvent} ${colourForCoach(item.coach).card}`}
                style={{ borderColor: colourForCoach(item.coach).border, borderLeftColor: colourForCoach(item.coach).accent }}
                onClick={() => { setUntimedDay(null); setSelectedEvent(item); }}>
                <strong>{item.event.learner || item.event.title}</strong>
                <span>{coachLabel(item.coach)} · {eventTime(item.event)} · {statusLabel(item.event.status)}</span>
              </button>
            ))}
          </div>
        </CalendarEventDialog>
      )}
      {selectedEvent && (
        <CalendarEventDialog
          title={selectedEvent.event.title}
          onClose={() => setSelectedEvent(null)}
          badges={<span className="rounded-full bg-primary-50 px-2.5 py-1 text-primary-700">{statusLabel(selectedEvent.event.status)}</span>}
          actions={<button type="button" onClick={() => onOpenCoach(selectedEvent.coach, selectedEvent.event)} className="inline-flex items-center gap-2 rounded-lg bg-primary-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-primary-700"><AppIcon className="ri-calendar-line" />Open coach timetable</button>}
        >
          {selectedEvent.event.bookingOnly && <BookingOnlyNotice />}
          <dl className="grid gap-4 text-sm sm:grid-cols-2">
            <div><dt className="text-xs text-foreground-500">Date</dt><dd className="mt-1 font-semibold">{parseLocalDate(eventDisplayDate(selectedEvent.event))?.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}</dd></div>
            <div><dt className="text-xs text-foreground-500">Time</dt><dd className="mt-1 font-semibold">{eventTime(selectedEvent.event)}</dd></div>
            <div><dt className="text-xs text-foreground-500">Coach</dt><dd className="mt-1 font-semibold">{coachLabel(selectedEvent.coach)}</dd></div>
            {selectedEvent.event.learner && <div><dt className="text-xs text-foreground-500">Learner</dt><dd className="mt-1 font-semibold">{selectedEvent.event.learner}</dd></div>}
            {selectedEvent.event.programme && <div><dt className="text-xs text-foreground-500">Programme</dt><dd className="mt-1 font-semibold">{selectedEvent.event.programme}</dd></div>}
          </dl>
          {selectedEvent.event.notes && <p className="mt-5 whitespace-pre-wrap break-words border-t border-foreground-100 pt-4 text-sm text-foreground-700">{selectedEvent.event.notes}</p>}
        </CalendarEventDialog>
      )}
      <div className="flex flex-col gap-4 border-b border-foreground-200/60 p-4 md:flex-row md:items-center md:justify-between md:p-6">
        <div>
          <div className="flex items-center gap-2">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-primary-100 text-primary-700">
              <AppIcon className="ri-calendar-2-line" />
            </span>
            <div>
              <h2 className="text-lg font-heading font-semibold text-foreground-900">All coaches calendar</h2>
              <p className="text-[12px] text-foreground-400">Sessions and reviews for the coaches on this page</p>
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter calendar by coach"
            value={selectedCoach}
            onChange={event => setSelectedCoach(event.target.value)}
            className="h-9 min-w-44 rounded-lg border border-foreground-200 bg-white px-3 text-[12px] font-semibold text-foreground-700 focus:border-primary-400 focus:outline-none"
          >
            <option value="all">All coaches on this page</option>
            {coaches.map(coach => <option key={coach.email} value={coach.email}>{coachLabel(coach)}</option>)}
          </select>
          <button type="button" onClick={() => setWeekStart(startOfWeek(new Date()))} className="h-9 rounded-lg border border-foreground-200 bg-white px-3 text-[12px] font-semibold text-foreground-700 hover:bg-background-100">Today</button>
          <div className="flex overflow-hidden rounded-lg border border-foreground-200 bg-white">
            <button type="button" aria-label="Previous week" onClick={() => moveWeek(-1)} className="flex h-9 w-9 items-center justify-center hover:bg-background-100"><AppIcon className="ri-arrow-left-s-line" /></button>
            <button type="button" aria-label="Next week" onClick={() => moveWeek(1)} className="flex h-9 w-9 items-center justify-center border-l border-foreground-200 hover:bg-background-100"><AppIcon className="ri-arrow-right-s-line" /></button>
          </div>
        </div>
      </div>

      <div className="flex flex-col gap-3 border-b border-foreground-200/60 px-4 py-3 md:flex-row md:items-center md:justify-between md:px-6">
        <p className="text-sm font-semibold text-foreground-800">
          {weekStart.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })} – {weekEnd.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })}
        </p>
        <div className="flex flex-wrap gap-4 text-[11px] text-foreground-500">
          <span><strong className="text-foreground-900">{loading || error || failedCoaches.length ? '—' : scheduledCount}</strong> scheduled</span>
          <span><strong className="text-foreground-900">{loading || error || failedCoaches.length ? '—' : needsScheduleCount}</strong> need scheduling</span>
          <span><strong className="text-foreground-900">{loading || error || failedCoaches.length ? '—' : activeCoachCount}</strong> coaches with activity</span>
        </div>
      </div>

      {failedCoaches.length > 0 && (
        <div className="mx-4 mt-4 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[12px] text-amber-800 md:mx-6">
          Calendar data is incomplete for: {failedCoaches.join(', ')}. Available events are shown below.
        </div>
      )}
      {(error || failedCoaches.length > 0) && <div role="alert" className="mx-4 mt-4 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800 md:mx-6">
        {error && <p>{error}</p>}
        <button type="button" disabled={loading} onClick={() => setReload(value => value + 1)} className="mt-1 font-semibold underline disabled:opacity-50">Retry calendar</button>
      </div>}

      <div className="p-4 md:p-6">
        {loading ? (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-5">
            {days.map(day => <div key={isoDate(day)} className="h-40 animate-pulse rounded-xl bg-background-100" />)}
          </div>
        ) : !coaches.length ? (
          <EmptyState variant="no-matches" icon="ri-group-line" title="No coaches to display" description="Select a coach or adjust the filters above to see their calendar." />
        ) : error ? (
          <EmptyState variant="empty" icon="ri-calendar-line" title="Calendar could not be loaded" description="Retry to load this week's sessions and reviews." />
        ) : !visibleEvents.length && failedCoaches.length > 0 ? (
          <EmptyState variant="empty" icon="ri-calendar-line" title="Calendar data is unavailable" description="Some calendars could not be read. This does not mean there are no sessions this week." />
        ) : !visibleEvents.length ? (
          <EmptyState variant="empty" icon="ri-calendar-check-line" title="No calendar activity this week" description="There are no sessions or reviews for the selected coaches in this week." />
        ) : (
          <div className={styles.viewport} role="region" aria-label="Weekly coach calendar" tabIndex={0}>
            <div className={styles.grid}>
              <div className={styles.corner}>Time</div>
              {dayLayouts.map(({ day, key }) => (
                <div key={key} className={styles.dayHeader} data-today={key === today}>
                  <strong>{day.getDate()}</strong>
                  <span>{day.toLocaleDateString('en-GB', { weekday: 'long' })}</span>
                </div>
              ))}
              {hasUntimedEvents && <>
                <div className={styles.untimedLabel}>Time<br />not set</div>
                {dayLayouts.map(({ day, key, untimed }) => (
                  <div key={key} className={styles.untimedDay} aria-label={`Time not set for ${day.toLocaleDateString('en-GB', { weekday: 'long' })}`}>
                    {untimed.slice(0, 2).map((item, index) => (
                      <button key={`${item.coach.email}-${item.event.eventKey || item.event.id}-${index}`} type="button" aria-haspopup="dialog"
                        title={`${item.event.learner || item.event.title} · ${coachLabel(item.coach)} · ${eventTime(item.event)}`}
                        onClick={() => setSelectedEvent(item)}
                        style={{ borderColor: colourForCoach(item.coach).border, borderLeftColor: colourForCoach(item.coach).accent }}
                        className={`${styles.untimedEvent} ${colourForCoach(item.coach).card}`}>
                        <strong>{item.event.learner || item.event.title}</strong>
                        <small>{coachLabel(item.coach)} · {eventTime(item.event)}</small>
                      </button>
                    ))}
                    {untimed.length > 2 && <button type="button" aria-haspopup="dialog" className={styles.more}
                      aria-label={`Show all ${untimed.length} events without a time for ${day.toLocaleDateString('en-GB', { weekday: 'long' })}`}
                      onClick={() => setUntimedDay(key)}>+{untimed.length - 2} more</button>}
                  </div>
                ))}
              </>}
              <div className={styles.timeGutter} style={{ height: gridHeight }} aria-hidden="true">
                {hours.map(hour => <div key={hour} className={styles.timeTick} style={{ top: (hour - hourRange.start) * HOUR_HEIGHT, height: HOUR_HEIGHT }}>{String(hour).padStart(2, '0')}:00</div>)}
              </div>
              {dayLayouts.map(({ day, key, timed }) => (
                <div key={key} className={styles.dayColumn} data-today={key === today} style={{ height: gridHeight }}
                  aria-label={`${day.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'short' })} scheduled events`}>
                  {timed.map(({ coach, event, start, end, displayEnd, lane, laneCount }, index) => {
                    const colour = colourForCoach(coach);
                    const label = `${event.learner || event.title} · ${eventTime(event)} · ${coachLabel(coach)} · ${statusLabel(event.status)}`;
                    return <button key={`${coach.email}-${event.eventKey || event.id}-${index}`} type="button" aria-haspopup="dialog"
                      title={label} aria-label={label} onClick={() => setSelectedEvent({ coach, event })}
                      className={`${styles.event} ${colour.card}`} data-compact={end - start < 30} data-short={end - start < 60}
                      style={{ borderColor: colour.border, borderLeftColor: colour.accent, top: (start / 60 - hourRange.start) * HOUR_HEIGHT,
                        height: Math.max(2, (displayEnd - start) / 60 * HOUR_HEIGHT - 2),
                        left: `calc(${lane / laneCount * 100}% + 3px)`, width: `calc(${100 / laneCount}% - 6px)` }}>
                      <span className={`${styles.eventTime} ${colour.text}`}>{eventTime(event)}</span>
                      <strong className={styles.eventTitle}>{event.learner || event.title}</strong>
                      <span className={styles.eventCoach}>{coachLabel(coach)}</span>
                      <span className={styles.eventStatus}>{statusLabel(event.status)}</span>
                    </button>;
                  })}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
