import { StudioRequiredBadge } from './StudioRequiredBadge';
import { ArrowLeft, ArrowRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import { pointTabHref } from '../point/workspace';

export interface StudioActivityNavigationData {
  embedded?: boolean;
  /** The Point workspace already renders this row above its header. */
  navigationProvidedByParent?: boolean;
  weekHref: string;
  /** Equal to weekHref for a week-level resource with no teaching Point. */
  pointHref: string;
  pointLabel: string;
  eyebrow: string;
  previous?: { href: string; title: string; expectedHours?: number | null };
  next?: { href: string; title: string; expectedHours?: number | null };
  completionHref: string | null;
}

const action = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-content-surface)] px-4 py-3 text-sm font-bold text-[var(--studio-text)]';

/** One destination row for all Studio activity engines, including week resources. */
export function StudioActivityNavigation({ navigation }: { navigation: StudioActivityNavigationData }) {
  if (navigation.navigationProvidedByParent) return null;
  const hasPoint = navigation.pointHref !== navigation.weekHref;
  return <nav data-studio-tone="navigation" aria-label="Studio activity navigation" className="mb-4 flex flex-wrap items-center gap-2 text-sm">
    <Link className={action} to={navigation.weekHref}><ArrowLeft size={16} aria-hidden="true" />Week Overview</Link>
    {hasPoint && <Link className={action} to={navigation.pointHref}><ArrowLeft size={16} aria-hidden="true" />Point Overview</Link>}
    {hasPoint && <Link className={action} to={pointTabHref(navigation.pointHref, 'activities')}><ArrowLeft size={16} aria-hidden="true" />All Point activities</Link>}
  </nav>;
}

/** Preserve existing sequential activity links without a duplicate Point return. */
export function StudioAdjacentActivities({ navigation }: { navigation: StudioActivityNavigationData }) {
  if (!navigation.previous && !navigation.next) return null;
  // Keep card tracks despite the global flex rule for links with direct icons.
  const card = '!grid min-w-0 items-center gap-3 rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-4 text-left sm:p-5';
  const label = 'block text-xs font-normal leading-5 text-[var(--studio-text-muted)]';
  const title = 'mt-1 block text-sm font-semibold leading-6 [overflow-wrap:anywhere] sm:text-base';
  return <nav data-studio-tone="navigation" aria-label="Adjacent activities" className="mt-5 grid gap-3 text-sm sm:grid-cols-2">
    {navigation.previous ? <Link className={`${card} grid-cols-[1.25rem_minmax(0,1fr)]`} to={navigation.previous.href}>
      <ArrowLeft size={18} aria-hidden="true" />
      <span className="min-w-0"><small className={label}>Previous activity</small><span className={title}>{navigation.previous.title}</span><StudioRequiredBadge hours={navigation.previous.expectedHours} /></span>
    </Link> : <span className="hidden sm:block" />}
    {navigation.next && <Link className={`${card} grid-cols-[minmax(0,1fr)_1.25rem]`} to={navigation.next.href}>
      <span className="min-w-0"><small className={label}>Next activity</small><span className={title}>{navigation.next.title}</span><StudioRequiredBadge hours={navigation.next.expectedHours} /></span>
      <ArrowRight size={18} aria-hidden="true" />
    </Link>}
  </nav>;
}
