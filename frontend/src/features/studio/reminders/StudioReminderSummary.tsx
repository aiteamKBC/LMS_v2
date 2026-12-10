import { Bell, ArrowRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useStudioReminders } from './context';
import { needsReminderAction } from './model';
import { StudioHeaderPopover } from '../shell/StudioHeaderPopover';
import { ReminderRow } from './StudioRemindersPage';
import { useStudioCoaching } from '../coaching/context';

export function StudioReminderBell({ onOpen }: { onOpen?: () => void }) {
  const data = useStudioReminders();
  const coaching = useStudioCoaching();
  if (!data) return null;
  return <StudioHeaderPopover tone="attention" title="Notifications" description="Your learning reminders, meetings and next steps."
    icon={<Bell size={21} aria-hidden="true" />} compact busy={data.loading}
    label={`Notifications${data.unread ? `, ${data.unread} unread` : ''}`} onOpen={() => { onOpen?.(); coaching?.requestLoad(); data.requestLoad(); }}
    triggerContent={() => <><Bell size={21} aria-hidden="true" />{data.unread > 0 && <span className="absolute right-0 top-0 rounded-full bg-[var(--studio-amber-surface)] text-[var(--studio-amber-ink)] px-1.5 text-[10px] font-semibold" aria-hidden="true">{data.unread > 99 ? '99+' : data.unread}</span>}</>}>
    {close => <>
      <div className="space-y-3 p-4">
        {data.preview && <p className="text-sm text-[var(--studio-text-muted)]">Read-only learner preview.</p>}
        {data.loading && <p role="status" className="text-sm">Loading your notifications…</p>}
        {!!data.errors.length && <div role="alert" className="rounded-xl border border-[var(--studio-border)] p-3 text-sm"><p>Some notifications are unavailable. Loaded reminders remain visible.</p><ul className="mt-2 list-disc pl-4">{data.errors.map(error => <li key={error}>{error}</li>)}</ul><button type="button" className="mt-2 font-semibold underline" onClick={data.refresh}>Try again</button></div>}
        {data.items.length ? <ul className="space-y-3" aria-label="Notifications">{data.items.map(item => <ReminderRow key={item.id} item={item} preview={data.preview} basePath={data.basePath} compact onNavigate={close} />)}</ul>
          : !data.loading && <p className="py-4 text-sm text-[var(--studio-text-muted)]">{data.errors.length ? 'Notifications are unavailable right now.' : 'No notifications to show.'}</p>}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--studio-border)] p-4 text-sm">
        <Link to={`${data.basePath}/reminders`} onClick={close} className="inline-flex min-h-11 items-center gap-2 font-semibold text-[var(--studio-accent-ink)]">View all reminders<ArrowRight size={16} aria-hidden="true" /></Link>
        {!data.preview && <button type="button" disabled={!data.unread || data.loading} onClick={data.markRead} className="min-h-11 font-semibold underline underline-offset-4 disabled:opacity-50">Mark reminders as read</button>}
      </div>
    </>}
  </StudioHeaderPopover>;
}

export function StudioReminderSummary() {
  const data = useStudioReminders();
  if (!data) return null;
  const count = data.items.filter(needsReminderAction).length;
  return <section data-studio-tone="attention" className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-5" aria-label="Smart Reminders summary">
    <div className="flex items-center gap-3"><Bell className="shrink-0 text-[var(--studio-amber-ink)]" size={21} aria-hidden="true" /><div><h2 className="text-sm font-semibold">Smart Reminders</h2><p className="mt-1 text-sm text-[var(--studio-text-muted)]">{data.loading ? 'Checking your learning reminders…' : data.errors.length ? `${count} need attention · Some categories unavailable` : count ? `${count} ${count === 1 ? 'item needs' : 'items need'} your attention` : 'No action required in your supported reminders'}</p></div></div>
    <Link className="inline-flex min-h-11 items-center gap-2 text-sm font-semibold underline underline-offset-4" to={`${data.basePath}/reminders`}>View reminders<ArrowRight size={16} aria-hidden="true" /></Link>
  </section>;
}
