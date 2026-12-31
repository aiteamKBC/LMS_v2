import { StudioRequiredBadge } from './StudioRequiredBadge';
import { ArrowRight, BookOpen, Headphones, Music2 } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { CanonicalWeek } from '@/api/weeklyLearning';
import type { weeklyCompanionResources } from '../home/weeklyResources';
import { studioActivityStudioHref } from '../learning/model';

const sections = {
  song: { title: 'Song of the Week', Icon: Music2, action: 'Play' },
  podcast: { title: 'Podcast of the Week', Icon: Headphones, action: 'Listen' },
  chapter_reading: { title: 'Book Chapter', Icon: BookOpen, action: 'Read' },
} as const;

export function StudioWeeklyResources({ week, groups }: {
  week: CanonicalWeek;
  groups: ReturnType<typeof weeklyCompanionResources>;
}) {
  return <nav aria-label="Other resources from this week" className="min-w-0 text-[var(--studio-text)]">
    <h2 className="mb-3 text-base font-bold">More from this week</h2>
    <div className="grid min-w-0 gap-4 sm:grid-cols-2 xl:grid-cols-1">
      {groups.map(({ role, activities }) => {
        const { title, Icon, action } = sections[role];
        return <section key={role} data-studio-tone={role === 'chapter_reading' ? 'reading' : 'audio'} aria-label={title}
        className="min-w-0 rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-5">
        <span className="mb-3 grid h-11 w-11 place-items-center rounded-xl bg-[var(--studio-content-surface)] text-[var(--studio-content-ink)]"><Icon size={22} aria-hidden="true" /></span>
        <h3 className="text-base font-bold">{title}</h3>
        <ul className="mt-3 grid list-none gap-4 p-0">
          {activities.map(resource => <li key={resource.id} className="min-w-0">
            <p className="break-words text-sm leading-relaxed text-[var(--studio-text-muted)]">{resource.title}</p>
            <StudioRequiredBadge hours={resource.expectedHours} />
            {resource.contentAvailable ? <Link to={studioActivityStudioHref(week, resource.id)} aria-label={`${action}: ${resource.title}`}
              className="mt-3 flex min-h-11 items-center justify-between gap-3 rounded-xl bg-[var(--studio-content-surface)] px-4 py-3 text-sm font-bold text-[var(--studio-content-ink)] transition-colors hover:bg-[var(--studio-surface-muted)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--studio-focus)]">
              {action}<ArrowRight size={17} aria-hidden="true" />
            </Link> : <p className="mt-2 text-sm text-[var(--studio-text-muted)]">Content unavailable</p>}
          </li>)}
        </ul>
      </section>; })}
    </div>
  </nav>;
}
