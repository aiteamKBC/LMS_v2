import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import { studioContentTone } from '../shared/contentTone';
import { CheckCircle2, ClipboardCheck, Headphones, Layers3, MessageSquareText, Play } from 'lucide-react';
import { Link } from 'react-router-dom';
import { componentContentKind } from '@/utils/learnerJourney';
import { studioStatusLabel } from '../learning/model';
import { pointResourceTitle } from './presentation';
import { pointTabHref, type pointResources, type PointActivity } from './workspace';

interface PointActivitySidebarProps {
  resources: ReturnType<typeof pointResources>;
  activeId: string;
  base: string;
  topic: string;
}

export function PointActivitySidebar({ resources, activeId, base, topic }: PointActivitySidebarProps) {
  return <aside data-studio-tone="learning" aria-labelledby="point-activities-heading" className="min-w-0 overflow-hidden rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] text-[var(--studio-text)] shadow-sm">
    <header className="flex items-center gap-3 border-b border-[var(--studio-border)] bg-[var(--studio-content-surface)] p-4">
      <Layers3 size={20} className="shrink-0 text-[var(--studio-content-ink)]" aria-hidden="true" />
      <div className="min-w-0"><h2 id="point-activities-heading" className="text-base font-semibold">Point activities</h2><p className="mt-1 break-words text-xs leading-5 text-[var(--studio-text-muted)]">{topic}</p></div>
    </header>
    <nav aria-label="Current Point activities" className="space-y-5 p-3">
      {resources.groups.map(section => <section key={section.title} aria-label={section.title}>
        <h3 className="mb-2 flex items-center justify-between gap-2 px-1 text-xs font-bold text-[var(--studio-text-muted)]">
          {section.title}<span className="rounded-full bg-[var(--studio-canvas)] px-2 py-1 tabular-nums">{section.items.length}</span>
        </h3>
        <ul className="m-0 list-none space-y-2 p-0">{section.items.map(activity => <li key={activity.id} data-studio-tone={studioContentTone(activity.type, activity.isQuiz)} data-component-id={activity.id}>
          <ActivityLink activity={activity} current={activity.id === activeId} topic={topic} base={base} />
        </li>)}</ul>
      </section>)}
    </nav>
  </aside>;
}

function ActivityLink({ activity, current, topic, base }: {
  activity: PointActivity; current: boolean; topic: string; base: string;
}) {
  const kind = componentContentKind(activity.type);
  const Icon = activity.isQuiz ? ClipboardCheck : kind === 'audio' ? Headphones
    : kind === 'video' ? Play : kind === 'reflection' ? MessageSquareText : Layers3;
  const completed = activity.status === 'completed';
  const content = <>
    <span className={`grid h-8 w-8 shrink-0 place-items-center rounded-lg ${completed ? 'bg-[var(--studio-sage-surface)] text-[var(--studio-sage-ink)]' : 'bg-[var(--studio-content-surface)] text-[var(--studio-content-ink)]'}`}>
      <Icon size={16} aria-hidden="true" />
    </span>
    <span className="min-w-0 flex-1">
      <span className="block break-words text-sm font-semibold leading-5">{pointResourceTitle(activity, topic)}</span>
      <span className="mt-1 flex flex-wrap items-center gap-1 text-xs leading-5 text-[var(--studio-text-muted)]">
        {completed && <CheckCircle2 size={13} className="text-[var(--studio-sage-ink)]" aria-hidden="true" />}
        <StudioRequiredBadge hours={activity.expectedHours} />{studioStatusLabel(activity.status)}{current && <span className="font-semibold text-[var(--studio-content-ink)]"> · Current</span>}
      </span>
      {!activity.contentAvailable && <span className="block text-xs leading-5 text-[var(--studio-text-muted)]">Content unavailable</span>}
    </span>
  </>;
  const className = `!flex min-h-11 !items-start !gap-3 rounded-xl border p-3 ${current ? 'border-[var(--studio-content-ink)] bg-[var(--studio-content-surface)]' : 'border-[var(--studio-border)] bg-[var(--studio-surface)]'}`;

  return activity.contentAvailable
    ? <Link to={pointTabHref(base, 'activities', activity.id)} aria-current={current ? 'page' : undefined} title={activity.title}
      className={`${className} transition-colors hover:border-[var(--studio-border-strong)] hover:bg-[var(--studio-content-surface)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--studio-focus)]`}>{content}</Link>
    : <div className={className} aria-disabled="true">{content}</div>;
}
