import { useRef, useState } from 'react';
import { coachFetch } from '@/lib/coachFetch';
import { useOutlookCalendar } from '../outlookCalendar';
import type { TimetableEvent } from '../page';

type Action = 'release' | 'replace';

interface Props {
  event: TimetableEvent;
  coachEmail: string;
  busy: boolean;
  onBusy: (busy: boolean) => void;
  onSaved: (notice: string) => void;
}

export function ReviewBookingControls({ event, coachEmail, busy, onBusy, onSaved }: Props) {
  const [open, setOpen] = useState(false);
  const [action, setAction] = useState<Action>('release');
  const [day, setDay] = useState(event.scheduledDate || '');
  const [selectedId, setSelectedId] = useState('');
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const pending = useRef(false);
  const outlook = useOutlookCalendar(open && action === 'replace' && day ? coachEmail : '', day, day, revision);
  const candidates = outlook?.events.filter(meeting => meeting.reference && !meeting.cancelled && !meeting.eventKey) || [];
  const chosen = candidates.find(meeting => meeting.id === selectedId);
  const enabled = action === 'release' || Boolean(chosen && !outlook?.error);
  async function submit() {
    if (pending.current || busy || !enabled) return;
    pending.current = true;
    onBusy(true);
    setError('');
    try {
      const response = await coachFetch('/coach_api/coach/timetable/booking/manage', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, learnerId: Number(event.learnerId), reviewKey: event.eventKey,
          bookingVersion: event.bookingVersion, reference: action === 'replace' ? chosen?.reference : undefined }),
      });
      const data = await response.json();
      if (!response.ok || data.action !== action) throw new Error(data.detail || 'Refresh the calendar to check the booking.');
      onSaved(action === 'replace' ? 'Outlook meeting linked to this review.' : 'LMS booking released.');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Refresh the calendar to check the booking.');
    } finally {
      pending.current = false;
      onBusy(false);
    }
  }
  return <div className={open ? 'w-full rounded-xl border border-primary-200 p-3' : ''}>
    <button type="button" aria-expanded={open} disabled={busy} onClick={() => { setOpen(!open); setError(''); }}
      className="rounded-lg border border-primary-200 px-3.5 py-2 text-sm font-bold text-primary-700">Manage booking</button>
    {open && <fieldset disabled={busy} className="mt-3 space-y-3 text-sm">
      <legend className="mb-2 font-semibold">{event.learner} · {event.scheduledDate} · {event.scheduledTime?.slice(0, 5)} UK time</legend>
      <label className="block">Booking action
        <select className="mt-1 block w-full rounded-lg border p-2" value={action}
          onChange={e => { setAction(e.target.value as Action); setError(''); }}>
          <option value="release">Release LMS booking only</option>
          {(event.source === 'mcr' || event.source === 'progress-review')
            && !['completed', 'awaiting-signature'].includes(event.status)
            && <option value="replace">Link a different Outlook meeting</option>}
        </select>
      </label>
      {action === 'release' ? <p>Remove the reserved LMS time and keep the learner’s review. Any Outlook invitation stays in its calendar. No cancellation message is sent.</p> : <>
        <label className="block">Outlook meeting date (UK)
          <input type="date" value={day} className="ml-2 rounded-lg border p-2"
            onChange={e => { setDay(e.target.value); setSelectedId(''); setError(''); }} />
        </label>
        {outlook?.error ? <p role="alert">{outlook.error} <button type="button" className="underline"
          onClick={() => setRevision(value => value + 1)}>Retry</button></p> : !day ? null : !outlook ? <p role="status">Loading meetings…</p>
          : !candidates.length ? <p role="status">No unlinked Teams meetings on this date.</p>
          : <label className="block">Choose the meeting for {event.learner}
            <select className="mt-1 block w-full rounded-lg border p-2" value={selectedId} onChange={e => setSelectedId(e.target.value)}>
              <option value="">Select a meeting</option>
              {candidates.map(meeting => <option key={meeting.id} value={meeting.id}>{meeting.clock} UK · {meeting.title}</option>)}
            </select>
          </label>}
        <p>The selected meeting will replace this review’s LMS booking. Both Outlook invitations stay as they are.</p>
      </>}
      {error && <p role="alert" className="text-red-700">{error}</p>}
      <button type="button" disabled={!enabled || busy} onClick={() => void submit()}
        className="rounded-lg bg-primary-600 px-4 py-2 font-semibold text-white disabled:opacity-50">
        {busy ? 'Saving…' : action === 'release' ? 'Confirm release' : 'Confirm replacement'}
      </button>
    </fieldset>}
  </div>;
}
