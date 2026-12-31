import { allocatedActivityHours } from '@/utils/activityPlan';

/** Match the canonical Required badge without changing completion or fetching data. */
export function StudioRequiredBadge({ hours }: { hours?: number | null }) {
  if (allocatedActivityHours(hours) == null) return null;
  return <span className="inline-flex w-fit shrink-0 items-center whitespace-nowrap rounded-md border border-[var(--studio-amber-border)] bg-[var(--studio-amber-surface)] px-2 py-0.5 text-xs font-semibold leading-5 !text-[var(--studio-amber-ink)]">Required</span>;
}
