import { StudioLoading } from '../shared/StudioLoading';
import { Bell, CalendarDays, Clock3, FileText, MessageSquareText, Video, ArrowRight, Check } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import { StudioPageHeader } from '../shared/StudioPageHeader';
import { studioCard } from '../progress/StudioProgress';
import { formatStudioUpcomingDate } from '../home/model';
import { needsReminderAction, reminderCategories, reminderStatuses, type StudioReminder } from './model';
import { useStudioReminders } from './context';
import { useStudioCoaching } from '../coaching/context';
import { StudioMeetingAction } from '../coaching/StudioCoachingSection';

const icons = { coaching: CalendarDays, sessions: Video, otjh: Clock3, deadlines: FileText, feedback: MessageSquareText };
const actionClass = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-[var(--studio-accent-surface)] px-4 py-3 text-sm font-semibold text-[var(--studio-text)]';

export default function StudioRemindersPage() {
  const data = useStudioReminders();
  const [params, setParams] = useSearchParams();
  if (!data) return <p role="alert" className={studioCard}>A verified learner is required to view reminders.</p>;
  const status = params.get('status') ?? 'all';
  const category = params.get('category') ?? 'all';
  const filtered = data.items.filter(item => (category === 'all' || item.category === category) && (status === 'all' || (status === 'action-required' ? needsReminderAction(item) : item.status === status)));
  const actionCount = data.items.filter(needsReminderAction).length;
  const update = (key: string, value: string) => { const next = new URLSearchParams(params); if (value === 'all') next.delete(key); else next.set(key, value); setParams(next); };
  return <div data-studio-tone="attention" className="space-y-6">
    <StudioPageHeader eyebrow="Your learning, at a glance" title="Smart Reminders" description="Your meetings, learning dates and next steps, together in Studio." compact
      action={<button type="button" className={actionClass} onClick={data.refresh}>Refresh reminders</button>} />
    {data.preview && <p className="rounded-xl bg-[var(--studio-accent-surface)] p-4 text-sm">Read-only learner preview. Joining, booking and notification changes are available only to the learner.</p>}
    <div className="grid gap-3 sm:grid-cols-3" aria-label="Reminder summary">
      {[['upcoming', 'Upcoming', data.items.filter(item => item.status === 'upcoming').length], ['action-required', 'Action required', actionCount], ['completed', 'Completed', data.items.filter(item => item.status === 'completed').length]].map(([key, title, count]) => <button type="button" key={key} data-studio-tone={key === 'completed' ? 'progress' : key === 'upcoming' ? 'learning' : 'attention'} onClick={() => update('status', String(key))} aria-pressed={status === key} className={`${studioCard} !p-5 text-left ${status === key ? '!bg-[var(--studio-content-surface)]' : ''}`}>
        <span className="text-sm text-[var(--studio-text-muted)]">{title}</span><strong className="mt-2 block text-[var(--studio-content-ink)] text-3xl font-semibold">{data.loading ? '…' : count}</strong>
      </button>)}
    </div>
    {!!data.errors.length && <div role="alert" className="rounded-xl border border-[var(--studio-gold)] bg-[var(--studio-gold-surface)] p-4 text-sm"><p>Some reminders are unavailable. Loaded categories remain visible.</p><ul className="mt-2 list-disc pl-5">{data.errors.map(error => <li key={error}>{error}</li>)}</ul><button type="button" className="mt-3 underline" onClick={data.refresh}>Try again</button></div>}
    <section className={studioCard} aria-label="Smart reminder list">
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[var(--studio-border)] pb-5">
        <div className="flex w-full flex-wrap gap-3 sm:w-auto">
          <label className="min-w-0 flex-1 text-sm sm:flex-none">Category<select value={category} onChange={event => update('category', event.target.value)} className="mt-2 block w-full rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-3"><option value="all">All categories</option>{Object.entries(reminderCategories).map(([key, title]) => <option key={key} value={key}>{title}</option>)}</select></label>
          <label className="min-w-0 flex-1 text-sm sm:flex-none">Status<select value={status} onChange={event => update('status', event.target.value)} className="mt-2 block w-full rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-3"><option value="all">All statuses</option>{Object.entries(reminderStatuses).map(([key, title]) => <option key={key} value={key}>{title}</option>)}</select></label>
        </div>
        {!data.preview && <button type="button" disabled={!data.unread || data.loading} className="min-h-11 text-sm font-semibold underline underline-offset-4 disabled:opacity-50" onClick={data.markRead}>Mark reminders as read</button>}
      </div>
      {data.loading && <StudioLoading label="Loading your reminders…" />}
      {filtered.length ? <ul className="divide-y divide-[var(--studio-border)]">{filtered.map(item => <ReminderRow key={item.id} item={item} preview={data.preview} basePath={data.basePath} />)}</ul> : !data.loading && <div className="py-12 text-center"><Bell className="mx-auto text-[var(--studio-accent-ink)]" size={30} aria-hidden="true" /><h2 className="mt-4 text-lg font-semibold">{data.errors.length ? 'No reminders could be shown for this selection' : data.items.length ? 'No reminders match these filters' : 'No reminders to show'}</h2><p className="mt-2 text-sm text-[var(--studio-text-muted)]">{data.items.length ? 'Try another category or status.' : 'Your supported learning reminders will appear here when available.'}</p>{(category !== 'all' || status !== 'all') && <button type="button" className={`${actionClass} mt-4`} onClick={() => setParams({})}>Clear filters</button>}</div>}
    </section>
    {data.metrics && <section className={`${studioCard} flex flex-wrap items-center justify-between gap-4`} aria-label="Programme OTJH summary"><div><h2 className="font-semibold">Programme OTJH</h2><p className="mt-2 text-sm">Accepted: {hours(data.metrics.otjh.actual)} · Target to date: {hours(data.metrics.otjh.targetToDate)} · Programme planned: {hours(data.metrics.otjh.planned)}</p></div><Link className={actionClass} to={`${data.basePath}/learning-record?view=hours`}>View hours<ArrowRight size={16} aria-hidden="true" /></Link></section>}
    <p className="text-sm leading-6 text-[var(--studio-text-muted)]">Reminders stay inside your Studio account. Monthly submission deadlines and Gateway or EPA milestones will appear when confirmed reminder information is available.</p>
  </div>;
}

function hours(value: number | null | undefined) { return value == null ? 'Unavailable' : `${value.toLocaleString('en-GB', { maximumFractionDigits: 2 })} h`; }

export function ReminderRow({ item, preview, basePath, compact = false, onNavigate }: { item: StudioReminder; preview: boolean; basePath: string; compact?: boolean; onNavigate?: () => void }) {
  const coaching = useStudioCoaching();
  const meeting = coaching?.all.find(entry => entry.key === item.meetingKey);
  const Icon = icons[item.category];
  const Heading = compact ? 'h3' : 'h2';
  const href = item.href.startsWith('/studio/') ? item.href.replace('/studio', basePath) : item.href;
  return <li data-studio-tone={item.category === 'coaching' ? 'coaching' : item.category === 'deadlines' || item.category === 'feedback' ? 'assessment' : item.category === 'otjh' ? 'progress' : 'learning'} className={compact ? 'flex items-start gap-3 rounded-xl border border-[var(--studio-content-border)] bg-[var(--studio-surface)] p-4' : 'flex items-start gap-4 py-6'}>
    <span className={`mt-1 grid h-11 w-11 shrink-0 place-items-center rounded-xl ${item.status === 'completed' ? 'bg-[var(--studio-sage-surface)] text-[var(--studio-sage-ink)]' : 'bg-[var(--studio-content-surface)] text-[var(--studio-content-ink)]'}`}><Icon size={21} aria-hidden="true" /></span>
    <div className="min-w-0 flex-1">
      <div className="flex flex-wrap items-center justify-between gap-2"><p className="text-xs font-medium text-[var(--studio-text-muted)]">{reminderCategories[item.category]}</p><span className={`text-xs ${needsReminderAction(item) ? 'text-[var(--studio-gold-ink)]' : 'text-[var(--studio-text-muted)]'}`}>{item.status === 'completed' && <Check className="mr-1 inline" size={14} aria-hidden="true" />}{item.statusLabel}</span></div>
      <Heading className={`mt-2 break-words font-semibold ${compact ? 'text-sm' : 'text-lg'}`}>{item.title}</Heading>
      {item.date && <p className="mt-2 text-sm font-medium">{formatStudioUpcomingDate(item.date)}{item.time ? ` · ${item.time.slice(0, 5)} UK time` : ''}</p>}
      <p className="mt-2 max-w-3xl text-sm leading-6 text-[var(--studio-text-muted)]">{item.detail}</p>
      {!preview && <div className="mt-4 flex flex-wrap gap-3">{meeting ? <StudioMeetingAction meeting={meeting} onNavigate={onNavigate} /> : <>{item.joinUrl && <a className={actionClass} href={item.joinUrl} target="_blank" rel="noopener noreferrer" onClick={onNavigate}>Join {item.category === 'coaching' ? 'meeting' : 'session'}</a>}<Link className="inline-flex min-h-11 items-center gap-2 text-sm font-semibold underline underline-offset-4" to={href} onClick={onNavigate}>{item.actionLabel}<ArrowRight size={15} aria-hidden="true" /></Link></>}{item.category === 'otjh' && <Link className="inline-flex min-h-11 items-center text-sm underline underline-offset-4" to={basePath} onClick={onNavigate}>Continue learning</Link>}</div>}
    </div>
  </li>;
}
