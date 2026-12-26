import { useState } from 'react';
import { CalendarEventDialog } from '@/components/feature/CalendarEventDialog';
import ProgrammeReviewTimeline, { type TimelineReview } from '@/pages/learner/reviews/ProgrammeReviewTimeline';
import { confirmedAptemMcmAppointment, type AptemMcmOption } from '@/pages/shared/nextReviewBooking';
import { eventIdentity, formatDateLabel, type CoachCalendarEvent } from './calendarEvents';
import { coachLearnerTimeline } from './coachLearnerTimeline';
import styles from './nextMcmChoiceDialog.module.css';

export function NextMcmChoiceDialog({
  choices, calendarEvents, learnerId, selectedKey, recommendedKey, currentReviewKey, historyUnavailable, onRetryHistory, onChoose, onClose,
}: {
  choices: AptemMcmOption<CoachCalendarEvent>[];
  calendarEvents: CoachCalendarEvent[];
  learnerId: string;
  selectedKey: string | null;
  recommendedKey: string | null;
  currentReviewKey: string | null;
  historyUnavailable?: boolean;
  onRetryHistory: () => void;
  onChoose: (event: CoachCalendarEvent) => void;
  onClose: () => void;
}) {
  const [activeId, setActiveId] = useState<string>();
  const options = choices.map(({ event, action }, index) => {
    const id = eventIdentity(event);
    const saved = Boolean(selectedKey && [event.formEventKey, event.eventKey, event.id].includes(selectedKey));
    const current = id === currentReviewKey;
    const aptem = confirmedAptemMcmAppointment(event);
    const booked = action === 'reschedule';
    const sequence = event.occurrenceNumber ?? event.sequence ?? index + 1;
    const item: TimelineReview = {
      id,
      title: `MCM ${sequence}`,
      date: (booked ? event.scheduledDate : aptem?.date || event.targetDate || event.date) || null,
      status: event.status === 'in-progress' ? 'in-progress' : booked || aptem ? 'scheduled' : 'planned',
      sequence,
      badge: current ? 'Current review' : saved ? 'Selected for this review' : id === recommendedKey ? 'Recommended' : undefined,
    };
    return { item, event, action, saved, time: booked ? event.scheduledTime : aptem?.time };
  });
  const initial = options.find(option => option.saved)
    ?? options.find(option => option.item.id === recommendedKey)
    ?? options.find(option => option.item.id === currentReviewKey);
  const active = options.find(option => option.item.id === activeId) ?? initial;

  const timeline = coachLearnerTimeline(calendarEvents, learnerId).mcr;
  const available = new Map(options.map(option => [option.item.id, option.item]));
  const displayedIds = new Set(timeline.map(item => item.id));
  const items = [
    ...timeline.map(item => {
      const choice = available.get(item.id);
      return choice ? { ...item, ...choice }
        : { ...item, selectable: false, badge: item.id === currentReviewKey ? 'Current review' : item.badge };
    }),
    ...options.filter(option => !displayedIds.has(option.item.id)).map(option => option.item),
  ];

  return <CalendarEventDialog title="Choose the next Monthly Coaching Meeting" contextLabel="Next meeting booking" onClose={onClose}>
    <div className={styles.content}>
      {historyUnavailable && <p role="status" className="mb-3 text-sm text-foreground-700">
        The full review history could not be loaded.{' '}
        <button type="button" className="font-semibold underline" onClick={onRetryHistory}>Retry review history</button>
      </p>}
      <ProgrammeReviewTimeline label="Monthly coaching" items={items}
        activeId={active?.item.id ?? null} initialFocusId={initial?.item.id} onSelect={setActiveId} showStatus scrollToActive eyebrow="" />
      {active ? <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-primary-200 bg-primary-50/50 p-4">
        <div className="min-w-0" aria-live="polite">
          <h3 className="text-sm font-semibold text-foreground-900">{active.item.title}</h3>
          <p className="mt-1 text-xs text-foreground-600">
            {formatDateLabel(active.item.date)}{active.time ? ` · ${active.time.slice(0, 5)} UK time` : ' · Planned'}
          </p>
        </div>
        <button type="button" onClick={() => onChoose(active.event)}
          className="rounded-lg bg-primary-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-primary-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-600">
          {active.action === 'reschedule' ? 'Reschedule' : 'Book meeting'}
        </button>
      </div> : (!historyUnavailable || options.length > 0) && <p className="text-sm text-foreground-600">
        {options.length ? 'Select a meeting to continue.' : 'There are no other eligible Monthly Coaching Meetings for this learner.'}
      </p>}
    </div>
  </CalendarEventDialog>;
}
