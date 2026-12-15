import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { assignmentDateRestriction, assignmentMonthBounds, assignmentTimeHours, clampAssignmentCalendarMonth, shiftAssignmentMonth } from './AssignmentTimeEntries.helpers';
import type { MonthlyAssignment } from '@/api/monthlyAssignment';
import { useEffect, useId, useState } from 'react';
import { fetchLearnerCalendarEvents, type BookingCalendarRules } from '@/api/learnerCalendar';
import type { LearnerKind } from '@/api/learnerDetail';

function HoursInput({ label, value, onChange, maximum }: { label: string; value: string; onChange: (value: string) => void; maximum: number }) {
  const id = useId();
  const hours = Number(value);
  const adjust = (direction: number) => {
    if (direction < 0 && hours <= 0.5) return;
    onChange(String(Number(Math.min(direction > 0 ? maximum : 8, Math.max(0.5, (Number.isFinite(hours) ? hours : 0) + direction * 0.5)).toFixed(2))));
  };
  const button = 'h-10 w-10 shrink-0 rounded-lg border border-slate-200 bg-slate-50 text-lg font-semibold text-slate-700 disabled:opacity-40';
  return <div className="min-w-0 text-sm">
    <label htmlFor={id}>{label}</label>
    <div className="mt-1 flex items-center gap-1">
      <button type="button" className={button} aria-label={`Decrease ${label} by half an hour`} disabled={hours <= 0.5} onClick={() => adjust(-1)}>&minus;</button>
      <input id={id} className="h-10 w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2 text-center disabled:bg-slate-100 [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
        type="number" min="0.01" max={maximum} step="any" value={value} onChange={event => onChange(event.target.value)}
        onKeyDown={event => { if (event.key === 'ArrowUp' || event.key === 'ArrowDown') { event.preventDefault(); adjust(event.key === 'ArrowUp' ? 1 : -1); } }}
        placeholder="e.g. 1.5" required />
      <button type="button" className={button} aria-label={`Increase ${label} by half an hour`} disabled={hours >= maximum} onClick={() => adjust(1)}>+</button>
    </div>
  </div>;
}

function WorkingDatePicker({ month, value, label, rules, disabled, onChange }: {
  month: string; value: string; label: string; rules: BookingCalendarRules | null;
  disabled: boolean; onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  useEffect(() => setOpen(false), [month, disabled]);
  const todayMonth = rules?.today?.slice(0, 7) || '';
  const [calendarMonth, setCalendarMonth] = useState(month);
  useEffect(() => {
    setCalendarMonth(clampAssignmentCalendarMonth(month, todayMonth));
  }, [month, todayMonth]);
  const bounds = assignmentMonthBounds(calendarMonth);
  const days = bounds ? Number(bounds.max.slice(-2)) : 0;
  const offset = bounds ? new Date(`${bounds.min}T12:00:00Z`).getUTCDay() : 0;
  const previousMonth = shiftAssignmentMonth(calendarMonth, -1);
  const nextMonth = shiftAssignmentMonth(calendarMonth, 1);
  const earliestMonth = rules?.coveredYears?.length ? `${Math.min(...rules.coveredYears)}-01` : '';
  const canGoPrevious = Boolean(previousMonth && (!earliestMonth || previousMonth >= earliestMonth));
  const canGoNext = Boolean(nextMonth && todayMonth && nextMonth <= todayMonth);
  return <div className="relative text-sm" onKeyDown={e => { if (e.key === 'Escape') setOpen(false); }}>
    <span>{label}</span>
    <button type="button" aria-label={label} aria-expanded={open} disabled={disabled || !bounds || !rules}
      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-left disabled:bg-slate-100"
      onClick={() => { setCalendarMonth(clampAssignmentCalendarMonth(month, todayMonth)); setOpen(current => !current); }}>{value || 'Choose date'}</button>
    {open && <div role="group" aria-label={`${label} calendar`} className="absolute right-0 z-20 mt-1 w-72 rounded-xl border border-slate-200 bg-white p-3 shadow-lg">
      <div className="mb-3 flex items-center justify-between gap-2">
        <button type="button" aria-label="Previous month" disabled={!canGoPrevious} onClick={() => setCalendarMonth(previousMonth)} className="rounded px-2 py-1 text-lg disabled:opacity-30">‹</button>
        <strong>{new Date(`${calendarMonth}-01T12:00:00Z`).toLocaleDateString('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' })}</strong>
        <button type="button" aria-label="Next month" disabled={!canGoNext} onClick={() => setCalendarMonth(nextMonth)} className="rounded px-2 py-1 text-lg disabled:opacity-30">›</button>
        <button type="button" aria-label="Close calendar" onClick={() => setOpen(false)}>×</button>
      </div>
      <div className="grid grid-cols-7 gap-1 text-center">
        {['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'].map(day => <span key={day} className="text-xs text-slate-500">{day}</span>)}
        {Array.from({ length: offset }, (_, index) => <span key={`blank-${index}`} />)}
        {Array.from({ length: days }, (_, index) => {
          const date = `${calendarMonth}-${String(index + 1).padStart(2, '0')}`;
          const reason = assignmentDateRestriction(date, rules);
          return <button type="button" key={date} aria-label={date} title={reason || date} disabled={Boolean(reason)} aria-pressed={value === date}
            className={`rounded p-2 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400 ${value === date ? 'bg-blue-600 text-white' : 'hover:bg-blue-50'}`}
            onClick={() => { onChange(date); setOpen(false); }}>{index + 1}</button>;
        })}
      </div>
      <p className="mt-2 text-xs text-slate-500">Previous months through today are available. Weekends, future dates and England & Wales bank holidays are unavailable.</p>
      <button type="button" className="mt-2 text-blue-700" onClick={() => { onChange(''); setOpen(false); }}>Clear date</button>
    </div>}
  </div>;
}

function assignmentDailyTimeHours(entries: MonthlyAssignment['timeEntries']) {
  const totals: Record<string, number> = {};
  for (const row of entries || []) {
    const hours = Number(row.hours);
    if (row.date && Number.isFinite(hours) && hours > 0) totals[row.date] = (totals[row.date] || 0) + hours;
  }
  return totals;
}

export function AssignmentTimeEntries({ month, entries, onChange, disabled, kind, learnerId, dailyLimit = true, showInitialTopic = true }: {
  kind: LearnerKind; learnerId: string; dailyLimit?: boolean; showInitialTopic?: boolean;
  month: string; entries: NonNullable<MonthlyAssignment['timeEntries']>;
  onChange: (entries: NonNullable<MonthlyAssignment['timeEntries']>) => void; disabled: boolean;
}) {
  const [rules, setRules] = useState<BookingCalendarRules | null>(null);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [emptyRowDismissed, setEmptyRowDismissed] = useState(false);
  useEffect(() => {
    let active = true;
    setRules(null); setError('');
    void fetchLearnerCalendarEvents(kind, learnerId, { force: retry > 0 }).then(result => {
      if (!result.bookingCalendar) throw new Error('Holiday calendar unavailable.');
      if (active) setRules(result.bookingCalendar);
    }).catch(() => { if (active) setError('Could not load bank holidays. Retry to choose a date.'); });
    return () => { active = false; };
  }, [kind, learnerId, retry]);
  const dailyTotals = assignmentDailyTimeHours(entries);
  const rows = entries.length ? entries : emptyRowDismissed || !showInitialTopic ? [] : [{ topic: '', hours: '', date: '' }];
  const update = (index: number, key: 'topic' | 'hours' | 'date', value: string) =>
    onChange(rows.map((row, i) => i === index ? { ...row, [key]: value } : row));
  const input = 'mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 disabled:bg-slate-100';
  return <fieldset disabled={disabled} className="space-y-3">
    <legend className="mb-3 text-sm text-slate-600">Add each topic, the hours you spent on it and the day you worked on it.</legend>
    {rows.map((row, index) => {
      const dateRestriction = row.date && rules ? assignmentDateRestriction(row.date, rules) : '';
      return <div key={index} className="grid gap-3 rounded-xl border border-slate-200 bg-white p-3 sm:grid-cols-[2fr_1fr_1.5fr_auto]">
      <label className="text-sm">Topic {index + 1}<input data-studio-guide={index === 0 ? "assignment-hours" : undefined} className={input} value={row.topic} maxLength={300} onChange={e => update(index, 'topic', e.target.value)} placeholder="e.g. Research and analysis" required /></label>
      <HoursInput label={`Hours ${index + 1}`} value={row.hours}
        maximum={dailyLimit && row.date ? Math.max(0, Number((8 - (dailyTotals[row.date] || 0) + (Number(row.hours) > 0 && Number.isFinite(Number(row.hours)) ? Number(row.hours) : 0)).toFixed(10))) : 8}
        onChange={value => update(index, 'hours', value)} />
      <WorkingDatePicker month={month} value={row.date} label={`Date ${index + 1}`} rules={rules} disabled={disabled} onChange={value => update(index, 'date', value)} />
      <button type="button" className="self-end rounded-lg px-3 py-2 text-sm text-red-700 disabled:opacity-40" onClick={() => { if (rows.length === 1) setEmptyRowDismissed(true); onChange(rows.filter((_, i) => i !== index)); }}>Remove topic {index + 1}</button>
      {Number(row.hours) > 8 && (!dailyLimit || !row.date) && <p role="alert" className="text-sm text-red-700 sm:col-span-4">{dailyLimit ? 'Maximum 8 hours per day across all assignments, including saved drafts.' : 'Each topic can have a maximum of 8 hours.'}</p>}
      {dateRestriction === 'Future dates unavailable' && <p role="alert" className="text-sm text-red-700 sm:col-span-4">Choose a date on or before today.</p>}
      {dateRestriction && dateRestriction !== 'Future dates unavailable' && <p role="alert" className="text-sm text-red-700 sm:col-span-4">{dateRestriction}: choose a working day.</p>}
    </div>;
    })}
    {dailyLimit && Object.entries(dailyTotals).filter(([, hours]) => hours > 8 + 1e-10).map(([date, hours]) =>
      <p key={date} role="alert" className="text-sm text-red-700">{date}: {Number(hours.toFixed(2))} hours entered. Maximum 8 hours per day across all assignments, including saved drafts.</p>)}
    {dailyLimit && <p className="text-sm text-slate-600">Maximum 8 hours per day across all your assignments, including saved drafts. Hours entered on different dates have separate daily limits.</p>}
    {!rules && !error && <p ><LoadingSkeleton label="Loading bank holidays…" variant="rows" /></p>}
    {error && <p role="alert">{error} <button type="button" onClick={() => setRetry(value => value + 1)}>Retry calendar</button></p>}
    {rows.length === 0 && <p className="text-sm text-slate-600">No learning time added. Add a topic and record its hours before submitting.</p>}
    <button type="button" className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-semibold" onClick={() => { setEmptyRowDismissed(false); onChange([...entries, { topic: '', hours: '', date: '' }]); }}>Add topic</button>
    <p className="text-sm font-semibold" aria-live="polite">Total learning time: {Number(assignmentTimeHours(entries).toFixed(2))} hours</p>
    <p className="text-xs text-slate-600">Choose a working date from a previous month through today. Use the plus and minus buttons to adjust by half an hour, or type hours directly: 1 = 1 hour, 1.5 = 1 hour 30 minutes.</p>
  </fieldset>;
}
