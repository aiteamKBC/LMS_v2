// Small presentational pieces shared by the three tabs. Styling follows the
// Email Delivery page (tiles, selects, table headers) so the two read as one
// console.
import { useId, type ReactNode } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';
import type { Tone } from './labels';

export const SELECT_CLASS =
  'min-w-0 max-w-full cursor-pointer rounded-xl border border-foreground-200/60 bg-background-50 px-3 py-2 text-[13px] text-foreground-700 focus:outline-none focus:ring-2 focus:ring-primary-200';

export const BUTTON_CLASS =
  'inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-primary-200/60 bg-primary-50/60 px-3 py-2 text-xs font-semibold text-primary-700 transition-colors hover:bg-primary-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 disabled:cursor-not-allowed disabled:opacity-50';

export const PANEL_CLASS = 'rounded-2xl border border-[var(--kbc-border)] bg-[var(--kbc-surface)]';

const TILE_TONE: Record<Tone, string> = {
  ok: 'bg-emerald-50/50 text-emerald-700',
  bad: '!bg-red-50/50 !text-red-700',
  warn: 'bg-amber-50/50 text-amber-700',
  neutral: 'bg-primary-100/60 text-primary-600',
};

/**
 * A headline figure. `unavailable` replaces the value with a labelled
 * "not available" state so a missing metric never reads as zero.
 */
export function MetricTile({ label, value, icon, tone = 'neutral', sub, unavailable, info }: {
  label: string;
  value: ReactNode;
  icon: string;
  tone?: Tone;
  sub?: ReactNode;
  unavailable?: string;
  /** How the figure is calculated, shown in a tooltip beside the label. */
  info?: string;
}) {
  return (
    <div className={`${PANEL_CLASS} p-3 md:p-4`} data-testid={`metric-${label}`}>
      <span className={`mb-3 flex h-10 w-10 items-center justify-center rounded-xl !bg-none !shadow-md shadow-primary-900/10 ${TILE_TONE[unavailable ? 'neutral' : tone]}`}>
        <AppIcon className={`${icon} text-sm`} aria-hidden="true"></AppIcon>
      </span>
      {unavailable ? (
        <p className="font-heading text-base font-semibold text-foreground-500">{unavailable}</p>
      ) : (
        <p className="font-heading text-2xl font-semibold tabular-nums text-primary-800">{value}</p>
      )}
      <p className="mt-1 flex items-center gap-1 text-[11px] text-foreground-400">
        {label}
        {info && <InfoTip label={`How ${label.toLowerCase()} is calculated`} text={info} />}
      </p>
      {sub && <p className="mt-0.5 text-[10px] text-foreground-400">{sub}</p>}
    </div>
  );
}

/** Keyboard- and hover-accessible explanation, announced to assistive tech. */
export function InfoTip({ label, text }: { label: string; text: string }) {
  const id = useId();
  return (
    <span className="group relative inline-flex">
      <button
        type="button"
        aria-label={label}
        aria-describedby={id}
        className="inline-flex cursor-help items-center rounded-full text-foreground-400 hover:text-primary-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
      >
        <AppIcon className="ri-information-line text-[13px]" aria-hidden="true"></AppIcon>
      </button>
      <span
        role="tooltip"
        id={id}
        className="pointer-events-none invisible absolute bottom-full left-1/2 z-20 mb-1.5 w-56 -translate-x-1/2 rounded-lg border border-background-200 bg-background-50 px-2.5 py-1.5 text-[11px] leading-snug text-foreground-700 opacity-0 shadow-md transition-opacity group-hover:visible group-hover:opacity-100 group-focus-within:visible group-focus-within:opacity-100"
      >
        {text}
      </span>
    </span>
  );
}

export function FilterSelect({ label, value, onChange, children }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  return (
    <label className="flex min-w-0 flex-col gap-1">
      <span className="text-[10px] font-semibold uppercase tracking-wider text-foreground-400">{label}</span>
      <select value={value} onChange={event => onChange(event.target.value)} className={SELECT_CLASS}>
        {children}
      </select>
    </label>
  );
}

export function SearchBox({ value, onChange, placeholder }: {
  value: string; onChange: (value: string) => void; placeholder: string;
}) {
  return (
    <label className="flex min-w-0 flex-1 flex-col gap-1">
      <span className="text-[10px] font-semibold uppercase tracking-wider text-foreground-400">Search</span>
      <span className="relative">
        <AppIcon className="ri-search-line pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-sm text-foreground-400" aria-hidden="true"></AppIcon>
        <input
          type="search"
          value={value}
          onChange={event => onChange(event.target.value)}
          placeholder={placeholder}
          maxLength={120}
          className="w-full rounded-xl border border-foreground-200/60 bg-background-50 py-2 pl-9 pr-3 text-[13px] text-foreground-700 focus:outline-none focus:ring-2 focus:ring-primary-200"
        />
      </span>
    </label>
  );
}

export interface SortState { key: string; dir: 'asc' | 'desc' }

/** Header cell that sorts server-side; announces its state to assistive tech. */
export function SortHeader({ label, sortKey, sort, onSort, align = 'left' }: {
  label: ReactNode;
  sortKey?: string;
  sort: SortState;
  onSort: (next: SortState) => void;
  align?: 'left' | 'right';
}) {
  const base = `px-4 py-2.5 text-[10px] font-medium uppercase tracking-wider text-foreground-400 whitespace-nowrap ${align === 'right' ? 'text-right' : 'text-left'}`;
  if (!sortKey) return <th scope="col" className={base}>{label}</th>;
  const active = sort.key === sortKey;
  const ariaSort = active ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none';
  return (
    <th scope="col" className={base} aria-sort={ariaSort}>
      <button
        type="button"
        onClick={() => onSort({ key: sortKey, dir: active && sort.dir === 'desc' ? 'asc' : 'desc' })}
        className="inline-flex cursor-pointer items-center gap-1 uppercase hover:text-primary-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
      >
        {label}
        <AppIcon
          className={active ? (sort.dir === 'asc' ? 'ri-arrow-up-s-line' : 'ri-arrow-down-s-line') : 'ri-arrow-down-s-line opacity-30'}
          aria-hidden="true"
        ></AppIcon>
      </button>
    </th>
  );
}

export function SectionCard({ title, description, actions, children }: {
  title: string; description?: ReactNode; actions?: ReactNode; children: ReactNode;
}) {
  return (
    <section className={`${PANEL_CLASS} p-4 md:p-5`} aria-label={title}>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-heading text-sm font-semibold text-primary-800">{title}</h2>
          {description && <p className="mt-1 text-[11px] leading-relaxed text-foreground-500">{description}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

/** Amber callout for data that does not exist (as opposed to a zero). */
export function UnavailableNote({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div role="note" className="flex items-start gap-3 rounded-xl border border-amber-200/60 bg-amber-50 p-4">
      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-amber-100">
        <AppIcon className="ri-eye-off-line text-sm text-amber-600" aria-hidden="true"></AppIcon>
      </span>
      <div>
        <p className="text-sm font-semibold text-amber-800">{title}</p>
        <p className="mt-1 text-[12px] text-amber-700">{children}</p>
      </div>
    </div>
  );
}

const BADGE_TONE: Record<Tone, string> = {
  ok: 'bg-emerald-50/50 text-emerald-700 border-emerald-200/60',
  bad: 'bg-red-50/50 text-red-700 border-red-200/60',
  warn: 'bg-amber-50/50 text-amber-700 border-amber-200/60',
  neutral: 'bg-primary-50/60 text-primary-700 border-primary-200/60',
};

/**
 * The console's status pill, keeping the label's own casing: the shared
 * StatusBadge capitalises every word, which would turn "Accepted by Gmail"
 * into "Accepted By Gmail".
 */
export function Badge({ label, tone }: { label: string; tone: Tone }) {
  return (
    <span className={`whitespace-nowrap rounded-full border px-2 py-0.5 text-[10px] font-semibold ${BADGE_TONE[tone]}`}>
      {label}
    </span>
  );
}
