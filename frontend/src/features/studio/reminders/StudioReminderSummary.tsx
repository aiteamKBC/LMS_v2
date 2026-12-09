import { Bell, ArrowRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useStudioReminders } from './context';
import { needsReminderAction } from './model';

export function StudioReminderBell() {
  const data = useStudioReminders();
  if (!data) return null;
  return <Link to={`${data.basePath}/reminders`} onClick={data.requestLoad} aria-busy={data.loading || undefined} className="relative inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-[var(--studio-text)] hover:bg-[var(--studio-accent-surface)]" aria-label={`Smart Reminders${data.unread ? `, ${data.unread} unread` : ''}`}>
    <Bell size={21} aria-hidden="true" />{data.unread > 0 && <span className="absolute right-0 top-0 rounded-full bg-[var(--studio-accent-surface)] px-1.5 text-[10px] font-semibold" aria-hidden="true">{data.unread > 99 ? '99+' : data.unread}</span>}
  </Link>;
}

export function StudioReminderSummary() {
  const data = useStudioReminders();
  if (!data) return null;
  const count = data.items.filter(needsReminderAction).length;
  return <section className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-5" aria-label="Smart Reminders summary">
    <div className="flex items-center gap-3"><Bell className="shrink-0 text-[var(--studio-accent-ink)]" size={21} aria-hidden="true" /><div><h2 className="text-sm font-semibold">Smart Reminders</h2><p className="mt-1 text-sm text-[var(--studio-text-muted)]">{data.loading ? 'Checking your learning reminders…' : data.errors.length ? `${count} need attention · Some categories unavailable` : count ? `${count} ${count === 1 ? 'item needs' : 'items need'} your attention` : 'No action required in your supported reminders'}</p></div></div>
    <Link className="inline-flex min-h-11 items-center gap-2 text-sm font-semibold underline underline-offset-4" to={`${data.basePath}/reminders`}>View reminders<ArrowRight size={16} aria-hidden="true" /></Link>
  </section>;
}
