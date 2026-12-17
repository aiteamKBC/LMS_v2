import { CalendarEventDialog } from '@/components/feature/CalendarEventDialog';
import { confirmedAptemMcmAppointment, type AptemMcmOption } from '@/pages/shared/nextReviewBooking';
import { eventIdentity, formatDateLabel, type CoachCalendarEvent } from './calendarEvents';

export function NextMcmChoiceDialog({ choices, selectedKey, onChoose, onClose }: {
  choices: AptemMcmOption<CoachCalendarEvent>[];
  selectedKey: string | null;
  onChoose: (event: CoachCalendarEvent) => void;
  onClose: () => void;
}) {
  return <CalendarEventDialog title="Choose the next Monthly Coaching Meeting" contextLabel="Next meeting booking" onClose={onClose}>
    <ul className="divide-y divide-background-200">
      {choices.map(({ event, action }, index) => {
        const key = eventIdentity(event);
        const selected = [event.formEventKey, event.eventKey, event.id].includes(selectedKey ?? '');
        const aptem = confirmedAptemMcmAppointment(event);
        const date = action === 'reschedule' ? event.scheduledDate : aptem?.date || event.targetDate || event.date;
        const time = action === 'reschedule' ? event.scheduledTime : aptem?.time;
        return <li key={key}>
          <button type="button" data-dialog-initial-focus={index === 0 ? '' : undefined} onClick={() => onChoose(event)}
            className="flex w-full flex-wrap items-center justify-between gap-2 rounded-xl px-3 py-3 text-left hover:bg-primary-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600">
            <span className="min-w-0 space-y-1">
              <span className="block text-sm font-semibold text-foreground-900">
                {event.sequence != null ? `MCM ${event.sequence}` : event.title}
                {(selected || index === 0) && <span className="ml-2 text-xs font-medium text-primary-800">
                  {selected ? 'Selected for this review' : 'Recommended'}
                </span>}
              </span>
              <span className="block text-xs text-foreground-600">
                {formatDateLabel(date)}{time ? ` · ${time.slice(0, 5)} UK time` : ' · Planned'}
              </span>
            </span>
            <span className="text-sm font-semibold text-primary-800">{action === 'reschedule' ? 'Reschedule' : 'Book'}</span>
          </button>
        </li>;
      })}
    </ul>
  </CalendarEventDialog>;
}
