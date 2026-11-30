import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router-dom';
import { AppIcon } from '@/components/feature/AppIcon';
import { showCurriculumConfirm } from '@/components/feature/CurriculumSweetAlert';
import {
  changeFreeCourseLearners,
  fetchFreeCourseLearners,
  type FreeCourseLearnersResponse,
} from '@/lib/curriculumApi';
import { learnerStatusLabel } from '../shared/entities/learnerStatusLabels';
import { LearnerAssignmentDrawer } from '../shared/entities/LearnerAssignmentDrawer';
import { moduleLearnerStatus, moduleLearnerStatuses } from '../module-builder/moduleLearnerStatus';

/**
 * The learner popup for a free course, built like the module one
 * (ModuleLearnerProgressDialog): totals, search, status filter, a card per
 * learner with View progress and Remove, and Assign more learners.
 *
 * Free courses carry no OTJH or KSB target, so cards show activity completion
 * only. Remove and Assign change Learner.learner_free_courses through the
 * curriculum endpoint; progress and history are never deleted.
 */

function initials(name: string) {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '--';
  return `${parts[0][0] || ''}${parts.length > 1 ? parts.at(-1)?.[0] || '' : ''}`.toUpperCase();
}

function tint(key: string) {
  const colors = ['bg-primary-100 text-primary-800', 'bg-secondary-100 text-secondary-800', 'bg-accent-100 text-accent-800', 'bg-emerald-100 text-emerald-800', 'bg-sky-100 text-sky-800'];
  let hash = 0;
  for (let index = 0; index < key.length; index += 1) hash = (hash * 31 + key.charCodeAt(index)) >>> 0;
  return colors[hash % colors.length];
}

function percent(done: number, total: number) {
  return total > 0 ? Math.round(done / total * 10000) / 100 : null;
}

function Bar({ value }: { value: number }) {
  const safe = Math.max(0, Math.min(100, value));
  return (
    <span className="mt-1 block h-1.5 w-full overflow-hidden rounded-full bg-background-200">
      <span className="block h-full rounded-full bg-emerald-500" style={{ width: `${Math.max(safe, safe ? 2 : 0)}%` }} />
    </span>
  );
}

function changeSummary(counts: { changed: number; unchanged: number; not_found: number; no_profile: number }, verb: string) {
  const parts = [`${counts.changed} learner${counts.changed === 1 ? '' : 's'} ${verb}.`];
  if (counts.unchanged) parts.push(`${counts.unchanged} already ${verb === 'assigned' ? 'had' : 'did not have'} this course.`);
  if (counts.no_profile) parts.push(`${counts.no_profile} could not be changed: they have no learner record yet.`);
  if (counts.not_found) parts.push(`${counts.not_found} could not be found.`);
  return parts.join(' ');
}

export function FreeCourseLearnersDialog({ courseId, courseName, canAssign = true, onClose, onChanged }: {
  courseId: string;
  courseName: string;
  /** False for an archived course: it must be restored before learners are added. */
  canAssign?: boolean;
  onClose: () => void;
  /** Learners were added or removed; the card's count should be re-read. */
  onChanged?: () => void;
}) {
  const dialog = useRef<HTMLDivElement>(null);
  const [data, setData] = useState<FreeCourseLearnersResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('all');
  const [assignOpen, setAssignOpen] = useState(false);
  const [removingId, setRemovingId] = useState<string | null>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const response = await fetchFreeCourseLearners(courseId, signal);
      if (!signal?.aborted) { setData(response); setError(null); }
    } catch (err) {
      if (!signal?.aborted) setError(err instanceof Error ? err.message : 'The learners for this free course could not be read.');
    }
  }, [courseId]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    dialog.current?.focus();
    return () => previous?.focus();
  }, []);

  const learners = data?.learners || [];
  const total = data?.totalActivities || 0;
  const statusOf = (learner: (typeof learners)[number]) => moduleLearnerStatus(learner.lifecycleStatus?.trim() || learner.programmeStatus || '');
  const statuses = [...moduleLearnerStatuses];
  for (const value of learners.map(statusOf)) {
    if (!statuses.some(option => option.value === value)) statuses.push({ value, label: learnerStatusLabel(value) });
  }
  const term = search.trim().replace(/\s+/g, ' ').toLowerCase();
  const visible = learners.filter(learner =>
    (status === 'all' || statusOf(learner) === status)
    && (learner.name || '').replace(/\s+/g, ' ').toLowerCase().includes(term));
  const completed = visible.reduce((sum, learner) => sum + learner.completedActivities, 0);
  const planned = visible.length * total;
  const totalPercent = percent(completed, planned);
  const loading = !data && !error;

  const remove = async (learner: (typeof learners)[number], name: string) => {
    const id = String(learner.id);
    await showCurriculumConfirm({
      title: `Remove ${name} from this free course?`,
      text: 'The learner will lose access to this course, but their progress and history are kept. You can assign them again later.',
      icon: 'warning',
      confirmButtonText: 'Remove learner',
      cancelButtonText: 'Keep learner',
      onConfirm: async () => {
        setRemovingId(id);
        try {
          const result = await changeFreeCourseLearners(courseId, { remove: [id] });
          if (result.counts.no_profile || result.counts.not_found) throw new Error(changeSummary(result.counts, 'removed'));
          await load();
          onChanged?.();
        } finally {
          setRemovingId(null);
        }
      },
    });
  };

  // As on modules, Assign more learners swaps the popup for the full learner
  // drawer (every learner, filters, Available / Currently assigned), and the
  // popup comes back, re-read, when the drawer closes.
  if (assignOpen) {
    return (
      <LearnerAssignmentDrawer
        target={{ scope: 'free_course', id: courseId, name: courseName }}
        onClose={() => { setAssignOpen(false); void load(); }}
        onAssigned={() => { onChanged?.(); }}
      />
    );
  }

  return createPortal(
    <div className="fixed inset-0 z-[90] flex items-center justify-center bg-black/50 p-3 backdrop-blur-sm" onClick={onClose}>
      <div
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-label={`${courseName} learners`}
        tabIndex={-1}
        onClick={event => event.stopPropagation()}
        onKeyDown={event => { if (event.key === 'Escape') onClose(); }}
        className="flex max-h-[90vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl bg-background-50 shadow-2xl"
      >
        <header className="flex items-start justify-between gap-4 border-b border-background-200 bg-white px-5 py-4">
          <div className="min-w-0">
            <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-primary-600">Assignments &amp; progress</p>
            <h2 className="mt-1 truncate text-lg font-heading font-black text-foreground-950">{courseName}</h2>
            <p className="mt-1 text-[11px] font-semibold text-foreground-500">
              {loading ? 'Loading learners…' : `${learners.length} learner${learners.length === 1 ? '' : 's'} assigned to this course`}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button type="button" onClick={() => setAssignOpen(true)} disabled={!canAssign}
              title={canAssign ? undefined : 'Restore this course before assigning learners.'}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 text-[11px] font-bold text-primary-700 hover:bg-primary-100 disabled:cursor-not-allowed disabled:opacity-60">
              <AppIcon name="ri-user-add-line" size={15}></AppIcon>
              Assign more learners
            </button>
            <button type="button" onClick={onClose} aria-label="Close learners" className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-foreground-400 hover:bg-background-100 hover:text-foreground-700">
              <AppIcon name="ri-close-line" size={17}></AppIcon>
            </button>
          </div>
        </header>

        {error && <p role="alert" className="border-b border-red-100 bg-red-50 px-4 py-2 text-xs font-semibold text-red-700">{error}</p>}

        {!error && <div className="grid gap-3 border-b border-background-200 bg-background-100/60 p-4">
          {loading ? <div className="h-20 animate-pulse rounded-xl border border-background-200 bg-background-50" /> : (
            <div className="rounded-xl border border-background-200 bg-background-50 p-3">
              <p className="text-[10px] font-bold uppercase tracking-wider text-foreground-400">Activities completed</p>
              <p className="mt-1 text-lg font-black text-foreground-900">{completed} <span className="text-[11px] font-bold text-foreground-400">/ {planned}</span></p>
              <Bar value={totalPercent || 0} />
              <p className="mt-1 text-[10px] font-semibold text-foreground-500">
                {totalPercent == null ? (total > 0 ? `N/A: no learners shown yet · this course has ${total} activit${total === 1 ? 'y' : 'ies'}` : 'N/A: this course has no components yet') : `${totalPercent}% of the course's current activities, shown learners`}
              </p>
            </div>
          )}
        </div>}

        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-background-200 px-4 py-3">
          <p role="status" className="text-[11px] font-semibold text-foreground-500">{visible.length} of {learners.length} assigned learners shown</p>
          <label className="relative w-full sm:ml-auto sm:w-64">
            <span className="sr-only">Search learners by name</span>
            <AppIcon name="ri-search-line" size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-foreground-400" />
            <input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Search by learner name..."
              disabled={Boolean(removingId)}
              className="min-h-9 w-full rounded-lg border border-background-300 bg-background-50 py-2 pl-9 pr-3 text-xs text-foreground-900 focus:outline-none focus:ring-2 focus:ring-primary-200" />
          </label>
          <label className="flex items-center gap-2 text-xs font-semibold text-foreground-600">Status
            <select aria-label="Learner status" value={status} disabled={loading || Boolean(removingId)} onChange={event => setStatus(event.target.value)}
              className="min-h-9 rounded-lg border border-background-300 bg-background-50 px-3 text-xs text-foreground-900 focus:outline-none focus:ring-2 focus:ring-primary-200">
              {statuses.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </label>
        </div>

        <div className="min-h-0 overflow-auto p-4">
          {loading ? (
            <div className="grid gap-3 lg:grid-cols-2">
              {[0, 1, 2, 3].map(index => <div key={index} className="h-28 animate-pulse rounded-xl border border-background-200 bg-background-50" />)}
            </div>
          ) : learners.length === 0 ? (
            <p className="rounded-xl border border-dashed border-background-300 bg-background-100 px-4 py-8 text-center text-[12px] font-semibold text-foreground-500">
              {error ? 'Learners could not be loaded.' : 'No learner is assigned to this free course yet. Use Assign more learners to add some.'}
            </p>
          ) : visible.length === 0 ? (
            <p className="rounded-xl border border-dashed border-background-300 bg-background-100 px-4 py-8 text-center text-[12px] font-semibold text-foreground-500">
              {term ? 'No assigned learners match your search and selected status.' : 'No assigned learners match this status.'}
            </p>
          ) : (
            <div className="grid gap-3 lg:grid-cols-2">
              {visible.map(learner => {
                const name = learner.name || learner.email || `Learner ${learner.id}`;
                const id = String(learner.id);
                const done = percent(learner.completedActivities, total);
                return (
                  <article key={id} className="rounded-xl border border-background-200 bg-background-50 p-3">
                    <div className="flex items-start gap-3">
                      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-[11px] font-extrabold ${tint(id)}`}>{initials(name)}</span>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[12.5px] font-bold text-foreground-900">{name}</p>
                        <p className="truncate text-[10px] text-foreground-500">{learner.email || 'No email on record'}</p>
                        <p className="mt-1 truncate text-[10px] font-semibold text-foreground-400">{[learner.cohort, learner.group].filter(Boolean).join(' · ') || 'No delivery group recorded'}</p>
                        <p className="mt-1 text-[10px] font-semibold text-primary-700">{statuses.find(option => option.value === statusOf(learner))?.label}</p>
                      </div>
                      <button
                        type="button"
                        disabled={Boolean(removingId)}
                        onClick={() => { void remove(learner, name); }}
                        className="shrink-0 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-[10px] font-bold text-red-700 hover:bg-red-100 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        {removingId === id ? 'Removing…' : 'Remove'}
                      </button>
                    </div>
                    <Link
                      to={`/curriculum/learner-module-progress?freeCourseId=${encodeURIComponent(courseId)}&enrolmentId=${encodeURIComponent(id)}`}
                      // Tells the progress page that Back is one step in history.
                      state={{ from: 'module-builder' }}
                      className="mt-3 inline-flex h-8 items-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 text-[10px] font-bold text-primary-700 hover:bg-primary-100"
                    >
                      <AppIcon name="ri-bar-chart-2-line" size={14}></AppIcon>
                      View progress
                    </Link>
                    <div className="mt-3">
                      <div className="flex items-baseline justify-between text-[10px] font-bold text-foreground-600">
                        <span>Activities completed</span>
                        <span>{learner.completedActivities} / {total}</span>
                      </div>
                      <Bar value={done || 0} />
                      <p className="mt-1 text-[10px] font-semibold text-foreground-400">{done == null ? 'This course has no components yet' : `${done}% complete`}</p>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
