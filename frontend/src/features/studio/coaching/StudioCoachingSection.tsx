import { CalendarDays } from 'lucide-react';
import { meetingTimeRange } from '@/pages/learner/reviews/featuredSession';
import { useStudioCoaching } from './context';
import { meetingKinds, meetingTitles, type StudioMeeting } from './model';
import { formatStudioUpcomingDate } from '../home/model';
import tokens from '../shared/studioTokens.module.css';

// Actions also render in dialog portals outside the Studio layout.
const actionClass = `${tokens.theme} inline-flex min-h-11 items-center justify-center rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-content-surface)] px-4 py-2 text-sm font-semibold text-[var(--studio-content-ink)] transition-colors hover:bg-[var(--studio-surface-muted)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--studio-focus)] disabled:opacity-50`;

export function StudioMeetingAction({ meeting, details = false, onNavigate }: { meeting: StudioMeeting; details?: boolean; onNavigate?: () => void }) {
  const data = useStudioCoaching();
  if (!data) return null;
  if (data.preview) return <span className="text-sm">Read-only learner preview</span>;
  return <div className={`flex flex-wrap items-center gap-2 ${details && meeting.canReschedule ? 'w-full justify-between' : ''}`}>
    {meeting.joinUrl ? <a data-studio-tone="coaching" className={actionClass} href={meeting.joinUrl} target="_blank" rel="noopener noreferrer">Join Meeting</a>
      : details && !meeting.bookingAction ? <span className="text-sm">{meeting.statusLabel}</span>
      : <button data-studio-tone="coaching" type="button" className={actionClass} onClick={() => { onNavigate?.(); data.open(meeting.key, Boolean(meeting.bookingAction)); }}>{meeting.primaryLabel}</button>}
    {meeting.canReschedule && <button data-studio-tone="coaching" type="button" className={actionClass} onClick={() => { onNavigate?.(); data.open(meeting.key, true); }}>Reschedule</button>}
  </div>;
}

export function StudioMeetingInformation({ meeting }: { meeting: StudioMeeting }) {
  const data = useStudioCoaching();
  return <div className="space-y-2 text-sm">
    <p>{meeting.date ? `${meeting.booked ? '' : 'Planned: '}${formatStudioUpcomingDate(meeting.date)}` : 'Date to be confirmed'}{meeting.booked && meeting.session.scheduledTime ? ` · ${meetingTimeRange(meeting.session)} UK time` : ''}</p>
    <p className="text-[var(--studio-text-muted)]">Coach: {meeting.booked ? meeting.session.coachName || data?.calendar?.currentCoach?.name || 'Not assigned' : data?.calendar?.currentCoach?.name || meeting.session.coachName || 'Not assigned'}{meeting.session.durationMinutes > 0 ? ` · ${meeting.session.durationMinutes} minutes` : ''}</p>
    <p className="text-[var(--studio-text-muted)]">{meeting.unavailableReason || meeting.description}</p>
  </div>;
}

export function StudioCoachingSection() {
  const data = useStudioCoaching();
  if (!data) return null;
  return <section data-studio-tone="coaching" aria-label="Coaching & Reviews" className={`${tokens.theme} space-y-4 text-[var(--studio-text)]`}>
    <div className="flex items-center gap-2"><CalendarDays size={20} aria-hidden="true" /><h2 className="text-xl font-semibold">Coaching &amp; Reviews</h2></div>
    {!!data.errors.length && <div role="alert" className="text-sm">{data.errors.join(' ')} <button type="button" className="underline" onClick={data.refresh}>Try again</button></div>}
    <div className="grid gap-4 md:grid-cols-2">
      {meetingKinds.map(kind => { const meeting = data.current[kind]; return <article key={kind} className="rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-5">
        <div className="mb-3 flex flex-wrap items-start justify-between gap-2"><h3 className="font-semibold">{meetingTitles[kind]}</h3>{meeting && <span className="rounded-full bg-[var(--studio-content-surface)] px-3 py-1 text-xs text-[var(--studio-content-ink)]">{meeting.statusLabel}</span>}</div>
        {meeting ? <><StudioMeetingInformation meeting={meeting} /><div className="mt-4"><StudioMeetingAction meeting={meeting} /></div></> : <p role={data.loading ? 'status' : undefined} className="text-sm text-[var(--studio-text-muted)]">{data.loading ? 'Loading your meeting…' : data.errors.length ? 'Meeting information is unavailable.' : 'No assigned meeting in your current programme schedule.'}</p>}
      </article>; })}
    </div>
  </section>;
}
