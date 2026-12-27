import { useEffect, useId, useRef, useState } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';
import type { McmPlanning, McmTarget, McmTargetOutcome } from '@/api/reviewInstances';
import { BUSINESS_TIME_ZONE } from '@/lib/timeZones';
import { dueLabel, firstTargetGap, type TargetGap } from './McmPlanningSection.helpers';

const MAX_TARGETS = 10;
const monthFormat = new Intl.DateTimeFormat('en-GB', { month: 'long', timeZone: 'UTC' });
const monthOptions = Array.from({ length: 12 }, (_, index) => ({
  value: String(index + 1).padStart(2, '0'),
  label: monthFormat.format(new Date(Date.UTC(2020, index, 1))),
}));
const dateFieldClass = 'mt-1 block h-10 w-full rounded-lg border border-background-300 bg-white px-2 text-sm font-normal focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500';

type TargetMonthDraft = { month: string; year: string };

const outcomes: { value: McmTargetOutcome; label: string }[] = [
  { value: 'not-reviewed', label: 'Not reviewed yet' },
  { value: 'achieved', label: 'Achieved' },
  { value: 'partial', label: 'Partly achieved' },
  { value: 'not-achieved', label: 'Not achieved' },
];

function newTarget(legacy?: McmTarget): McmTarget {
  return {
    id: globalThis.crypto?.randomUUID?.() || `mcm-${Date.now()}-${Math.random().toString(36).slice(2)}`,
    focus: legacy?.focus || '', evidence: legacy?.evidence || '', dueAt: '',
  };
}

export function McmPlanningSection({ planning, targets, previousOutcomes, onTargetsChange, onOutcomeChange, readOnly, invalid = false, focusRequest, reviewLabel = 'MCM', periodLabel = 'this review' }: {
  planning: McmPlanning;
  targets: McmTarget[];
  previousOutcomes: Record<string, McmTargetOutcome>;
  onTargetsChange: (targets: McmTarget[]) => void;
  onOutcomeChange: (targetId: string, status: McmTargetOutcome) => void;
  readOnly: boolean;
  invalid?: boolean;
  focusRequest?: (TargetGap & { sequence: number }) | null;
  reviewLabel?: string;
  periodLabel?: string;
}) {
  const [previousOpen, setPreviousOpen] = useState(false);
  const [openTargetId, setOpenTargetId] = useState<string | null>(null);
  const [monthDrafts, setMonthDrafts] = useState<Record<string, TargetMonthDraft>>({});
  const [customYearTargets, setCustomYearTargets] = useState<Record<string, boolean>>({});
  const currentYear = Number(new Intl.DateTimeFormat('en-GB', { year: 'numeric', timeZone: BUSINESS_TIME_ZONE }).format(new Date()));
  const suggestedYears = Array.from({ length: 16 }, (_, offset) => String(currentYear - 5 + offset));
  const panelId = useId();
  const invalidWasShown = useRef(false);
  const pendingNewTargetId = useRef<string | null>(null);
  const addTargetRef = useRef<HTMLButtonElement>(null);
  const missingFieldRef = useRef<HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement | null>(null);
  useEffect(() => {
    if (invalid && !invalidWasShown.current) {
      const gap = firstTargetGap(targets);
      if (gap?.targetId) setOpenTargetId(gap.targetId);
    }
    invalidWasShown.current = invalid;
  }, [invalid, targets]);
  useEffect(() => {
    if (focusRequest?.targetId && !readOnly) setOpenTargetId(focusRequest.targetId);
  }, [focusRequest, readOnly]);
  useEffect(() => {
    if (!focusRequest || readOnly) return;
    if (focusRequest.field === 'add') addTargetRef.current?.focus();
    else if (openTargetId === focusRequest.targetId) missingFieldRef.current?.focus();
  }, [focusRequest, openTargetId, readOnly]);
  const updateTarget = (index: number, change: Partial<McmTarget>) => {
    onTargetsChange(targets.map((target, position) => position === index ? { ...target, ...change } : target));
  };
  const updateTargetMonth = (index: number, date: TargetMonthDraft) => {
    const target = targets[index];
    const dueMonth = date.month && /^[1-9]\d{3}$/.test(date.year) ? `${date.year}-${date.month}` : '';
    setMonthDrafts(drafts => {
      const next = { ...drafts };
      if (dueMonth) delete next[target.id];
      else next[target.id] = date;
      return next;
    });
    if (dueMonth || target.dueMonth) updateTarget(index, { dueMonth, dueAt: '', dueLocal: undefined });
  };
  const addTarget = (legacy?: McmTarget) => {
    const target = newTarget(legacy);
    pendingNewTargetId.current = target.id;
    onTargetsChange([...targets, target]);
    setOpenTargetId(target.id);
  };

  return <div className="space-y-4">
    {planning.previousInstanceId && planning.previousTargets.length > 0 && <section className="overflow-hidden rounded-xl border border-primary-200 bg-primary-50/40" aria-label={`Previous ${reviewLabel} targets`}>
      <button type="button" aria-expanded={previousOpen} aria-controls={previousOpen ? `${panelId}-previous` : undefined} onClick={() => setPreviousOpen(open => !open)} className="flex w-full items-center gap-3 px-4 py-3 text-left text-sm font-semibold text-primary-900 hover:bg-primary-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary-600">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white text-primary-700"><AppIcon className="ri-history-line" /></span>
        <span className="min-w-0 flex-1">Targets agreed in the previous {reviewLabel}</span>
        <span className="rounded-full bg-white px-2.5 py-0.5 text-xs font-bold text-primary-700">{planning.previousTargets.length}</span>
        <AppIcon className={previousOpen ? 'ri-arrow-up-s-line' : 'ri-arrow-down-s-line'} />
      </button>
      {previousOpen && <div id={`${panelId}-previous`} className="divide-y divide-primary-100 border-t border-primary-100 bg-white">
        {planning.previousTargets.map((target, index) => <article key={target.id} className="grid gap-3 px-4 py-3 sm:grid-cols-[minmax(0,1fr)_12rem] sm:items-center">
          <div className="min-w-0">
            <p className="break-words text-sm font-semibold text-foreground-900">{index + 1}. {target.focus || 'Target not recorded'}</p>
            <p className="mt-0.5 break-words text-xs text-foreground-600">Evidence: {target.evidence || 'Not recorded'}</p>
            <p className="mt-1 text-xs font-medium text-violet-700">Due {dueLabel(target)}</p>
          </div>
          {readOnly ? <span className="w-fit rounded-full bg-background-100 px-2.5 py-1 text-xs font-semibold text-foreground-700">{outcomes.find(outcome => outcome.value === (previousOutcomes[target.id] || 'not-reviewed'))?.label}</span>
            : <label className="block text-xs font-semibold text-foreground-700">Outcome in this {reviewLabel}
              <select value={previousOutcomes[target.id] || 'not-reviewed'} onChange={event => onOutcomeChange(target.id, event.target.value as McmTargetOutcome)} className="mt-1 block h-9 w-full rounded-lg border border-background-300 bg-white px-2 text-sm font-medium text-foreground-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
                {outcomes.map(outcome => <option key={outcome.value} value={outcome.value}>{outcome.label}</option>)}
              </select>
            </label>}
        </article>)}
      </div>}
    </section>}

    <section aria-label={`Agreed targets for ${periodLabel}`}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-base font-bold text-foreground-900">Agreed targets for {periodLabel}<span className="rounded-full bg-primary-50 px-2 py-0.5 text-xs font-bold text-primary-700">{targets.length}</span></h3>
          <p className="mt-1 text-xs text-foreground-600">{readOnly ? 'Actions, evidence and target months agreed for this review.' : 'Add each action, its expected evidence and target month.'}</p>
        </div>
        {!readOnly && targets.length < MAX_TARGETS && <button ref={addTargetRef} type="button" onClick={() => addTarget()} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-primary-300 bg-white px-3 text-xs font-semibold text-primary-700 hover:bg-primary-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500"><AppIcon className="ri-add-line" />Add target</button>}
      </div>
      {invalid && <p role="alert" className="mb-3 rounded-lg border border-red-200 bg-red-50 p-3 text-xs font-semibold text-red-800">Add a target and complete its action, expected evidence and target month before submitting this review.</p>}
      {!targets.length && planning.legacyTargets.length > 0 && <div className="mb-3 rounded-lg border border-amber-200 bg-amber-50 p-3">
        <p className="text-xs font-semibold text-amber-900">Existing notes</p>
        <p className="mt-1 whitespace-pre-wrap text-sm text-amber-950">{planning.legacyTargets[0].focus || 'Target not recorded'}</p>
        <p className="mt-1 whitespace-pre-wrap text-xs text-amber-900">Evidence: {planning.legacyTargets[0].evidence || 'Not recorded'}</p>
        {!readOnly && <button type="button" onClick={() => addTarget(planning.legacyTargets[0])} className="mt-2 text-xs font-semibold text-amber-900 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-700">Add a target month to these notes</button>}
      </div>}
      {targets.length ? <div className="divide-y divide-background-200 overflow-hidden rounded-xl border border-background-200 bg-white">
        {targets.map((target, index) => {
          const open = openTargetId === target.id;
          const detailsId = `${panelId}-target-${index}`;
          const [savedYear = '', savedMonth = ''] = target.dueMonth?.split('-') ?? [];
          const { month, year } = monthDrafts[target.id] ?? { month: savedMonth, year: savedYear };
          const missingDate = focusRequest?.targetId === target.id && focusRequest.field === 'dueAt';
          const customYear = customYearTargets[target.id];
          const yearOptions = /^[1-9]\d{3}$/.test(year) && !suggestedYears.includes(year)
            ? [...suggestedYears, year].sort()
            : suggestedYears;
          return <article key={target.id}>
            <button type="button" aria-expanded={open} aria-controls={open ? detailsId : undefined} aria-label={`${readOnly ? 'View' : 'Edit'} target ${index + 1}: ${target.focus.trim() || 'New target'}`} onClick={() => setOpenTargetId(open ? null : target.id)} className={`flex w-full items-center gap-3 px-3 py-3 text-left hover:bg-primary-50/40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary-500 sm:px-4 ${open ? 'bg-primary-50/40' : ''}`}>
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary-50 text-xs font-bold text-primary-700">{index + 1}</span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold text-foreground-900">{target.focus.trim() || (readOnly ? 'Target not recorded' : 'New target')}</span>
                <span className="mt-0.5 block truncate text-xs text-foreground-500">{target.evidence.trim() || (readOnly ? 'Evidence not recorded' : 'Add expected evidence')}</span>
                <span className={`mt-1 block text-xs font-medium sm:hidden ${target.dueAt || target.dueMonth ? 'text-primary-700' : 'text-amber-700'}`}>{target.dueAt || target.dueMonth ? dueLabel(target) : readOnly ? 'No target month recorded' : 'Add target month'}</span>
              </span>
              <span className={`hidden shrink-0 rounded-md px-2.5 py-1 text-right text-xs font-medium sm:block ${target.dueAt || target.dueMonth ? 'bg-background-100 text-foreground-700' : 'bg-amber-50 text-amber-800'}`}>{target.dueAt || target.dueMonth ? dueLabel(target) : readOnly ? 'No target month recorded' : 'Add target month'}</span>
              <AppIcon className={`shrink-0 text-foreground-500 ${open ? 'ri-arrow-up-s-line' : 'ri-arrow-down-s-line'}`} />
            </button>
            {open && <div id={detailsId} className="border-t border-background-200 bg-background-50 px-4 py-4 sm:pl-14">
              {readOnly ? <div className="grid gap-3 text-sm text-foreground-800 sm:grid-cols-2">
                <p className="whitespace-pre-wrap"><span className="block text-xs font-semibold text-foreground-500">Target / action</span>{target.focus || 'Not recorded'}</p>
                <p className="whitespace-pre-wrap"><span className="block text-xs font-semibold text-foreground-500">Expected evidence</span>{target.evidence || 'Not recorded'}</p>
                <p className="text-xs font-semibold text-primary-800 sm:col-span-2">{target.dueMonth ? 'Target month' : 'Previously saved deadline'}: {dueLabel(target)}</p>
              </div> : <>
                <div className="space-y-3">
                  <label className="block text-xs font-semibold text-foreground-800">Target / action *
                    <textarea ref={element => { if (focusRequest?.targetId === target.id && focusRequest.field === 'focus') missingFieldRef.current = element; if (element && pendingNewTargetId.current === target.id) { pendingNewTargetId.current = null; element.focus(); } }} value={target.focus} maxLength={300} rows={2} onChange={event => updateTarget(index, { focus: event.target.value })} aria-invalid={invalid && focusRequest?.targetId === target.id && focusRequest.field === 'focus'} className="mt-1 block min-h-20 w-full rounded-lg border border-background-300 bg-white px-3 py-2 text-sm font-normal focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500" />
                  </label>
                  <label className="block text-xs font-semibold text-foreground-800">Expected evidence *
                    <textarea ref={element => { if (focusRequest?.targetId === target.id && focusRequest.field === 'evidence') missingFieldRef.current = element; }} value={target.evidence} maxLength={300} rows={2} onChange={event => updateTarget(index, { evidence: event.target.value })} aria-invalid={invalid && focusRequest?.targetId === target.id && focusRequest.field === 'evidence'} className="mt-1 block min-h-20 w-full rounded-lg border border-background-300 bg-white px-3 py-2 text-sm font-normal focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500" />
                  </label>
                </div>
                <div className="mt-4 flex flex-wrap items-end justify-between gap-3 border-t border-background-200 pt-3">
                  <fieldset className="min-w-0 w-full text-xs font-semibold text-foreground-800 sm:w-72">
                    <legend>Target month and year *</legend>
                    <div className="mt-1 grid grid-cols-2 gap-2">
                      <label className="min-w-0">Month
                        <select ref={element => { if (missingDate && !month) missingFieldRef.current = element; }}
                          value={month} onChange={event => updateTargetMonth(index, { month: event.target.value, year })}
                          aria-required="true" aria-invalid={invalid && missingDate && !month} className={dateFieldClass}>
                          <option value="">Select month</option>
                          {monthOptions.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
                        </select>
                      </label>
                      <div className="min-w-0">
                        <label className="block">Year
                          <select ref={element => { if (missingDate && month && !customYear) missingFieldRef.current = element; }}
                            value={customYear ? 'other' : year}
                            onChange={event => {
                              const selection = event.target.value;
                              setCustomYearTargets(current => ({ ...current, [target.id]: selection === 'other' }));
                              if (selection !== 'other') updateTargetMonth(index, { month, year: selection });
                            }}
                            aria-required="true" aria-invalid={invalid && missingDate && !customYear && !year} className={dateFieldClass}>
                            <option value="">Select year</option>
                            {yearOptions.map(option => <option key={option} value={option}>{option}</option>)}
                            <option value="other">Other year</option>
                          </select>
                        </label>
                        {customYear && <label className="mt-2 block">Enter year
                          <input ref={element => { if (missingDate && month) missingFieldRef.current = element; }}
                            inputMode="numeric" maxLength={4} placeholder="YYYY" value={year}
                            onChange={event => updateTargetMonth(index, { month, year: event.target.value.replace(/\D/g, '') })}
                            aria-required="true" aria-invalid={invalid && missingDate && !/^[1-9]\d{3}$/.test(year)} className={dateFieldClass} />
                        </label>}
                      </div>
                    </div>
                    {(target.dueMonth || target.dueAt) && <span className="mt-1 block text-xs font-medium text-foreground-600">{target.dueAt && !target.dueMonth ? 'Previously saved exact deadline' : 'Selected'}: {dueLabel(target)}</span>}
                  </fieldset>
                  <button type="button" aria-label={`Remove target ${index + 1}`} onClick={() => { onTargetsChange(targets.filter((_, position) => position !== index)); setOpenTargetId(null); }} className="rounded-lg px-2 py-2 text-xs font-semibold text-red-700 hover:bg-red-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-red-600">Remove target</button>
                </div>
              </>}
            </div>}
          </article>;
        })}
      </div> : !planning.legacyTargets.length && <p className="rounded-xl border border-dashed border-background-300 bg-background-50 px-4 py-6 text-center text-sm text-foreground-500">No targets added yet.</p>}
    </section>
  </div>;
}
