import { CalendarDays, ChevronDown } from 'lucide-react';
import { useStudioCoaching } from './context';
import { meetingKinds } from './model';
import { StudioMeetingAction, StudioMeetingInformation } from './StudioCoachingSection';
import { StudioHeaderPopover } from '../shell/StudioHeaderPopover';

export function StudioCoachingDropdown({ onOpen }: { onOpen?: () => void }) {
  const data = useStudioCoaching();
  if (!data) return null;
  return <StudioHeaderPopover tone="coaching" title="Coaching & Reviews" description="Your coaching conversations and progress reviews, all in one place."
    icon={<CalendarDays size={21} aria-hidden="true" />} onOpen={() => { onOpen?.(); data.requestLoad(); }}
    triggerContent={open => <><CalendarDays size={19} className="shrink-0" aria-hidden="true" /><span className="leading-snug">Coaching &amp; Reviews</span>
      <ChevronDown size={15} className={`hidden shrink-0 transition-transform sm:block ${open ? 'rotate-180' : ''}`} aria-hidden="true" /></>}>
    {close => (
      <div className="space-y-3 p-4">
        {!!data.errors.length && <div role="alert" className="rounded-xl border border-[var(--studio-border)] p-3 text-sm">{data.errors.join(' ')} <button type="button" className="font-semibold underline" onClick={data.refresh}>Try again</button></div>}
        {meetingKinds.map(kind => {
          const meeting = data.current[kind];
          const title = kind === 'mcr' ? 'Monthly Coaching Meeting (MCM)' : 'Progress Review (PR)';
          return <section key={kind} aria-label={title} className="rounded-xl border border-[var(--studio-content-border)] bg-[var(--studio-surface)] p-4">
            <div className="mb-3 flex flex-wrap items-start justify-between gap-2"><h3 className="text-sm font-semibold">{title}</h3>
              {meeting && <span className="rounded-full bg-[var(--studio-content-surface)] px-2.5 py-1 text-xs font-semibold text-[var(--studio-content-ink)]">{meeting.statusLabel}</span>}</div>
            {meeting ? <><StudioMeetingInformation meeting={meeting} /><div className="mt-4"><StudioMeetingAction meeting={meeting} onNavigate={close} /></div></>
              : <p role={data.loading ? 'status' : undefined} className="text-sm text-[var(--studio-text-muted)]">{data.loading ? 'Loading your meeting…' : data.errors.length ? 'Meeting information is unavailable.' : 'No assigned meeting in your current programme schedule.'}</p>}
          </section>;
        })}
      </div>
    )}
  </StudioHeaderPopover>;
}
