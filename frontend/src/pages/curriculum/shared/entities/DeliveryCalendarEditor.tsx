import { useEffect, useMemo, useRef } from 'react';
import { type CurriculumHoliday, type DeliveryCalendarPolicy } from '@/lib/curriculumApi';
import { CALENDAR_COUNTRIES, CALENDAR_DAYS, calendarPreset, effectiveCalendarHolidays } from './deliveryCalendar';

interface Props {
  value: DeliveryCalendarPolicy | null;
  onChange: (value: DeliveryCalendarPolicy | null) => void;
  legacyHolidays: CurriculumHoliday[];
  inheritedPolicy?: DeliveryCalendarPolicy | null;
  inheritedExcludedIds?: Array<string | number>;
  module?: boolean;
  startDate: string;
  endDate: string;
  onHolidaysChange: (rows: CurriculumHoliday[]) => void;
  onReadyChange: (ready: boolean) => void;
}

export function DeliveryCalendarEditor(props: Props) {
  const { value, onChange, legacyHolidays, inheritedPolicy, inheritedExcludedIds, module } = props;
  const callbacks = useRef(props);
  callbacks.current = props;
  const inherited = value === null && module;
  const policy = value || (module ? inheritedPolicy : null) || { ...calendarPreset(), excludedHolidayIds: (inheritedExcludedIds || []).map(String) };
  const foreign = policy.country !== 'GB';
  const ready = !foreign;
  const rows = useMemo(() => foreign ? [] : effectiveCalendarHolidays(null, legacyHolidays), [foreign, legacyHolidays]);
  const effective = useMemo(() => {
    const selected = effectiveCalendarHolidays(value || (module ? inheritedPolicy || null : null), rows);
    if (!inherited) return selected;
    const excluded = new Set((inheritedExcludedIds || []).map(String));
    return selected.filter(row => !excluded.has(String(row.id)));
  }, [value, module, inheritedPolicy, rows, inherited, inheritedExcludedIds]);
  const signature = JSON.stringify(effective);
  useEffect(() => { callbacks.current.onHolidaysChange(JSON.parse(signature) as CurriculumHoliday[]); }, [signature]);
  useEffect(() => { callbacks.current.onReadyChange(ready); }, [ready]);

  const customizedPolicy = { ...policy, manualHolidays: [], excludedHolidayIds: [...new Set([
    ...policy.excludedHolidayIds, ...(inherited ? (inheritedExcludedIds || []).map(String) : []),
  ])] };
  const update = (patch: Partial<DeliveryCalendarPolicy>) => onChange({ ...customizedPolicy, ...patch });
  const toggleHoliday = (id: string) => update({ excludedHolidayIds: policy.excludedHolidayIds.includes(id)
    ? policy.excludedHolidayIds.filter(item => item !== id) : [...policy.excludedHolidayIds, id] });
  const label = CALENDAR_COUNTRIES.find(item => item[0] === policy.country)?.[1] || policy.country;

  return <section aria-label="Delivery calendar" className="space-y-3 rounded-xl border border-background-200 bg-background-50 p-4">
    <div className="flex items-center justify-between gap-3">
      <h3 className="text-sm font-semibold">Calendar &amp; holidays</h3>
      {module && <button type="button" className="text-xs font-semibold text-primary-700" onClick={() => onChange(inherited
        ? { ...policy, excludedHolidayIds: [...new Set([...policy.excludedHolidayIds, ...(inheritedExcludedIds || []).map(String)])] }
        : null)}>{inherited ? 'Customize this module' : 'Use cohort calendar'}</button>}
    </div>
    <p className="text-xs text-foreground-600">{module
      ? 'Teaching days and times come from the Group, unless you choose a Custom weekly schedule. This section sets days off.'
      : 'Groups set teaching days and times. Modules inherit these holiday settings unless customized.'}</p>
    {inherited ? <>
      <p className="text-xs text-foreground-600">Using the cohort calendar: {label}. Weekly rest days: {policy.weekendDays.join(', ') || 'None'}.</p>
      <p className="text-xs text-foreground-500">Edit the cohort calendar for shared changes. Customize this module only if it needs different days off.</p>
    </>
      : <>
        <label className="block text-xs font-semibold">Country
          <select className="mt-1 w-full rounded-lg border border-background-300 bg-white p-2 text-sm" value={policy.country}
            onChange={event => onChange({ ...calendarPreset(event.target.value), excludedHolidayIds: policy.excludedHolidayIds })}>
            {foreign && <option value={policy.country} disabled>Unsupported calendar — choose England</option>}
            {CALENDAR_COUNTRIES.map(([code, name]) => <option key={code} value={code}>{name}</option>)}
          </select>
        </label>
        <fieldset>
          <legend className="text-xs font-semibold">Weekly rest days — confirm or change</legend>
          <p className="mt-1 text-xs text-foreground-500">Select days off each week. Public holidays are separate, and the Group timetable stays unchanged.</p>
          <div className="mt-2 flex flex-wrap gap-3">{CALENDAR_DAYS.map(day => <label key={day} className="flex items-center gap-1 text-xs">
            <input type="checkbox" checked={policy.weekendDays.includes(day)} onChange={() => update({ weekendDays: policy.weekendDays.includes(day)
              ? policy.weekendDays.filter(item => item !== day) : [...policy.weekendDays, day] })} />{day}
          </label>)}</div>
        </fieldset>
        <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={policy.observePublicHolidays}
          onChange={event => update({ observePublicHolidays: event.target.checked })} />Apply public holidays</label>
        <p className="text-xs text-foreground-500">Apply official holiday dates for {label}, separately from weekly rest days.</p>
      </>}
    {foreign && <p role="alert" className="text-xs text-red-700">Only England is supported. {inherited ? 'Update the cohort calendar or customize this module to choose England.' : 'Choose England to continue.'}</p>}
    {!inherited && value !== null && <>
      <fieldset className="max-h-48 space-y-2 overflow-y-auto">
        <legend className="text-xs font-semibold">England bank holidays</legend>
        <p className="text-xs text-foreground-500">Selected dates are days off. Untick a date if teaching should go ahead.</p>
        {rows.map(row => <label key={String(row.id)} className="flex items-start gap-2 text-xs">
          <input type="checkbox" checked={!policy.excludedHolidayIds.includes(String(row.id)) && policy.observePublicHolidays}
            disabled={!policy.observePublicHolidays} onChange={() => toggleHoliday(String(row.id))} />
          <span>{row.startDate}{row.endDate !== row.startDate ? ` – ${row.endDate}` : ''}: {row.label} (Public holiday)</span>

        </label>)}
      </fieldset>
    </>}
    {!module && value === null && <button type="button" className="text-xs font-semibold text-primary-700" onClick={() => onChange(policy)}>Customize England calendar</button>}
    {!module && value !== null && <button type="button" className="text-xs font-semibold text-primary-700" onClick={() => onChange(null)}>Restore England default</button>}
    <p className="text-xs text-foreground-500">Changes apply to this {module ? 'module' : 'cohort'}. Existing Teams meetings are updated separately.</p>
  </section>;
}
