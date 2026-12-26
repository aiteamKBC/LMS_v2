import { useEffect, useState } from 'react';
import { coachFetch } from '@/lib/coachFetch';
import type { TimetableEvent } from './page';

export interface OutlookMeeting {
  id: string;
  title: string;
  startsAt: string;
  endsAt: string;
  day: string;
  clock: string;
  endDay: string;
  endClock: string;
  allDay: boolean;
  cancelled: boolean;
  category: string;
  eventKey: string | null;
  evidenceLinked?: boolean;
  bookingLinkAllowed?: boolean;
  organizerManaged: boolean;
  meetingLink: string;
  reference: string | null;
}

export type OutlookReviewLinkPurpose = 'booking' | 'evidence';

/** A reference is issued by the server only for an eligible, unmatched occurrence. */
export function isUnlinkedOutlookMeeting(event: TimetableEvent | null): event is TimetableEvent & { outlook: OutlookMeeting } {
  return event?.source === 'outlook' && Boolean(event.outlook?.reference) && !event.outlook.eventKey
    && !event.outlook.cancelled && !event.outlook.evidenceLinked;
}

export function useOutlookCalendar(owner: string, start: string, end: string, revision: number) {
  const scope = JSON.stringify([owner, start, end]);
  const [result, setResult] = useState<{
    scope: string;
    events: OutlookMeeting[];
    reviewBookingRevision?: string;
    evidenceLinksAvailable?: boolean;
    error?: string;
  }>();
  useEffect(() => {
    if (!owner) return;
    const controller = new AbortController();
    const query = new URLSearchParams({ start, end });
    let pending = false;
    async function refresh() {
      if (pending || document.visibilityState === 'hidden') return;
      pending = true;
      try {
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(45_000)]);
        const response = await coachFetch('/coach_api/coach/timetable/outlook?' + query, { signal, cache: 'no-store' });
        if (!response.ok) throw new Error('Outlook meetings could not be loaded.');
        const data = await response.json();
        if (!Array.isArray(data.events)) throw new Error('Outlook returned an incomplete calendar.');
        if (!controller.signal.aborted) setResult({
          scope, events: data.events, reviewBookingRevision: data.reviewBookingRevision,
          evidenceLinksAvailable: data.evidenceLinksAvailable !== false,
        });
      } catch {
        if (!controller.signal.aborted) setResult(previous => ({
          scope, events: previous?.scope === scope ? previous.events : [],
          evidenceLinksAvailable: previous?.scope === scope ? previous.evidenceLinksAvailable : undefined,
          error: 'Outlook could not be refreshed. Calendar bookings may be out of date.',
        }));
      } finally {
        pending = false;
      }
    }
    void refresh();
    const timer = window.setInterval(refresh, 300000);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [owner, start, end, revision, scope]);
  return result?.scope === scope ? result : undefined;
}

function hour(clock: string) {
  const [h, m] = clock.split(':').map(Number);
  return h + m / 60;
}

export function calendarCardKey(event: TimetableEvent) {
  return event.outlook ? `outlook:${event.outlook.id}:${event.date}` : event.id;
}

export function mergeOutlookCalendar(local: TimetableEvent[], remote: OutlookMeeting[], first: string, last: string) {
  const byKey = new Map<string, TimetableEvent>();
  for (const row of local) {
    for (const key of [row.id, row.eventKey, row.calendarEventKey]) if (key) byKey.set(key, row);
  }
  const result = new Map<string, TimetableEvent & { outlook: OutlookMeeting }>();
  for (const meeting of remote) {
    const linked = meeting.eventKey ? byKey.get(meeting.eventKey) : undefined;
    const lecture = !linked && meeting.category === 'LECTURE' && local.find(row =>
      row.source === 'live-session' && meeting.meetingLink && row.meetingLink === meeting.meetingLink
      && (row.date || row.scheduledDate) === meeting.day && row.startHour === hour(meeting.clock));
    const existing = linked || lecture;
    const begin = meeting.day < first ? first : meeting.day;
    const end = meeting.endDay < last ? meeting.endDay : last;
    for (let date = begin; date <= end;) {
      if (date === meeting.endDay && date !== meeting.day && meeting.endClock === '00:00') break;
      const stamp = new Date(date + 'T00:00:00Z');
      const firstDay = date === meeting.day;
      const startHour = firstDay ? hour(meeting.clock) : 0;
      const endHour = date === meeting.endDay ? hour(meeting.endClock) : 24;
      const id = firstDay && existing ? existing.id : 'outlook:' + meeting.id + ':' + date;
      const card = {
        ...(existing || { title: meeting.title, type: 'admin', source: 'outlook', priority: 'normal' }),
        id, date, year: stamp.getUTCFullYear(), month: stamp.getUTCMonth(), dayOfMonth: stamp.getUTCDate(),
        dayOfWeek: ((stamp.getUTCDay() + 6) % 7) as TimetableEvent['dayOfWeek'],
        startHour, endHour, timeLabel: meeting.allDay ? 'All day' : firstDay ? meeting.clock : '00:00',
        status: meeting.cancelled ? 'cancelled' : existing?.status || 'scheduled',
        organizerManaged: meeting.organizerManaged || existing?.organizerManaged,
        outlook: meeting,
      } satisfies TimetableEvent;
      result.set(calendarCardKey(card), card);
      stamp.setUTCDate(stamp.getUTCDate() + 1);
      date = stamp.toISOString().slice(0, 10);
    }
  }
  return [...result.values()];
}
