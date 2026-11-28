import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { importCountryCalendar, previewModuleSessionPlan, type CurriculumHoliday, type DeliveryCalendarPolicy, type ModuleHolidayCalendar, type ModuleHolidayDecision } from '@/lib/curriculumApi';
import { CALENDAR_DAYS, calendarPreset, effectiveCalendarHolidays, englandCalendarHolidays, moduleCalendarRows, changeModuleDecision, resetModuleDecisions } from './deliveryCalendar';
import { PRIVATE_CLOSURE_SAVE_MESSAGE } from './calendarSaveSafety';

import { useCalendarCountries } from './useCalendarCountries';

interface Props {
  value: DeliveryCalendarPolicy | null;
  onChange: (value: DeliveryCalendarPolicy | null) => void;
  legacyHolidays: CurriculumHoliday[];
  inheritedPolicy?: DeliveryCalendarPolicy | null;
  inheritedExcludedIds?: Array<string | number>;
  module?: boolean;
  moduleCatalogueId?: string;
  cohortId?: string;
  calendarGeneration?: unknown;
  decisions?: ModuleHolidayDecision[];
  onDecisionsChange?: (decisions: ModuleHolidayDecision[]) => void;
  onCalendarChange?: (calendar: ModuleHolidayCalendar | null) => void;
  startDate: string;
  endDate: string;
  onHolidaysChange: (rows: CurriculumHoliday[]) => void;
  onReadyChange: (ready: boolean) => void;
  onDraftChange?: (hasDraft: boolean) => void;
}

export function DeliveryCalendarEditor(props: Props) {
  const { value, onChange, legacyHolidays, inheritedPolicy, inheritedExcludedIds, module, startDate, endDate } = props;
  const [loaded, setLoaded] = useState<{ key: string; rows: CurriculumHoliday[] } | null>(null);
  const [error, setError] = useState('');
  const [moduleCalendar, setModuleCalendar] = useState<{ key: string; calendar: ModuleHolidayCalendar } | null>(null);
  const [moduleError, setModuleError] = useState('');
  const [manualName, setManualName] = useState('');
  const [manualStart, setManualStart] = useState('');
  const [manualEnd, setManualEnd] = useState('');
  const [showExtraHoliday, setShowExtraHoliday] = useState(false);
  const extraHolidayId = useId();
  const extraHolidayToggle = useRef<HTMLButtonElement>(null);
  const callbacks = useRef(props);
  callbacks.current = props;
  const hasDraft = Boolean(manualName || manualStart || manualEnd);
  useEffect(() => { callbacks.current.onDraftChange?.(hasDraft); }, [hasDraft]);
  const reference = useCalendarCountries();
  const inherited = value === null && module;
  const root = reference.countries.find(country => country.code === 'GB' && country.isSupported);
  const initialPolicy = value || (module ? inheritedPolicy : null) || (root
    ? { ...calendarPreset(reference.countries), excludedHolidayIds: (inheritedExcludedIds || []).map(String) } : null);
  const supported = Boolean(initialPolicy && reference.countries.some(country => country.code === initialPolicy.country && country.isSupported));
  const referenceReady = !reference.loading && !reference.error && supported;
  const country = initialPolicy?.country || '';
  const foreign = Boolean(initialPolicy && initialPolicy.country !== 'GB' && initialPolicy.observePublicHolidays);
  const canonical = Boolean(module && props.moduleCatalogueId);
  const moduleKey = canonical && referenceReady ? JSON.stringify([props.moduleCatalogueId, props.cohortId, value, startDate, endDate,
    props.calendarGeneration, inheritedPolicy, legacyHolidays, reference.countries]) : '';
  const requestKey = !canonical && referenceReady && foreign && startDate && endDate ? `${country}:${startDate}:${endDate}` : '';
  const calendar = moduleCalendar?.key === moduleKey ? moduleCalendar.calendar : null;
  const policy = calendar ? { ...calendar.effectivePolicy, manualHolidays: initialPolicy?.manualHolidays || [], excludedHolidayIds: [] } : initialPolicy;
  const ready = referenceReady && (canonical ? Boolean(calendar && !moduleError) : (!foreign || Boolean(requestKey && loaded?.key === requestKey && !error)));

  useEffect(() => {
    let active = true;
    setModuleError('');
    callbacks.current.onCalendarChange?.(null);
    if (!moduleKey) return;
    const [moduleCatalogueId, cohortId, calendarPolicy, start, end] = JSON.parse(moduleKey) as [string, string, DeliveryCalendarPolicy | null, string, string];
    previewModuleSessionPlan({ moduleCatalogueId, cohortId, calendarPolicy, startDate: start, endDate: end, calendarOnly: true })
      .then(result => {
        if (!active) return;
        if (!result.holidayCalendar || result.holidayCalendar.moduleCatalogueId !== moduleCatalogueId) throw new Error('The Module calendar could not be verified.');
        setModuleCalendar({ key: moduleKey, calendar: result.holidayCalendar });
        callbacks.current.onCalendarChange?.(result.holidayCalendar);
      }).catch((reason: unknown) => {
        if (active) setModuleError(reason instanceof Error ? reason.message : 'Could not read the Module holiday calendar.');
      });
    return () => { active = false; };
  }, [moduleKey]);

  useEffect(() => {
    let active = true;
    setError('');
    if (!requestKey) return;
    importCountryCalendar(country, startDate, endDate).then(result => {
      if (active) setLoaded({ key: requestKey, rows: result.holidays });
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : 'Could not load the country calendar.');
    });
    return () => { active = false; };
  }, [requestKey, country, startDate, endDate]);

  const rows = useMemo(() => country === 'GB' ? englandCalendarHolidays(legacyHolidays) : loaded?.key === requestKey ? loaded.rows : [],
    [country, legacyHolidays, loaded, requestKey]);
  const effective = useMemo(() => {
    if (canonical) return calendar ? [
      ...moduleCalendarRows(calendar, props.decisions ?? calendar.decisions).filter(row => row.effective),
      ...effectiveCalendarHolidays(value, value?.manualHolidays || []),
    ] : [];
    const selected = effectiveCalendarHolidays(value || (module ? inheritedPolicy || null : null), rows);
    if (!inherited) return selected;
    const excluded = new Set((inheritedExcludedIds || []).map(String));
    return selected.filter(row => !excluded.has(String(row.id)));
  }, [value, module, inheritedPolicy, rows, inherited, inheritedExcludedIds, canonical, calendar, props.decisions]);
  const signature = JSON.stringify(effective);
  useEffect(() => { if (referenceReady) callbacks.current.onHolidaysChange(JSON.parse(signature) as CurriculumHoliday[]); }, [signature, referenceReady]);
  useEffect(() => { callbacks.current.onReadyChange(ready); }, [ready]);

  if (!policy || !referenceReady) return <section aria-label="Delivery calendar" className="space-y-3 rounded-xl border p-4">
    {reference.loading ? <LoadingSkeleton label="Loading delivery calendar countries..." /> : <>
      <p role="alert">{reference.error || `The stored country ${country || '(inherited)'} is unavailable. Calendar changes and calculations are blocked.`}</p>
      <button type="button" onClick={() => void reference.reload()}>Retry country reference</button>
    </>}
  </section>;

  const customizedPolicy = { ...policy, excludedHolidayIds: [...new Set([
    ...policy.excludedHolidayIds, ...(inherited && !canonical ? (inheritedExcludedIds || []).map(String) : []),
  ])] };
  const update = (patch: Partial<DeliveryCalendarPolicy>) => onChange({ ...customizedPolicy, ...patch });
  const toggleHoliday = (id: string) => update({ excludedHolidayIds: policy.excludedHolidayIds.includes(id)
    ? policy.excludedHolidayIds.filter(item => item !== id) : [...policy.excludedHolidayIds, id] });
  const selectedCountry = reference.countries.find(item => item.code === policy.country);
  const label = selectedCountry?.label || policy.country;

  return <section aria-label="Delivery calendar" className="space-y-3 rounded-xl border border-background-200 bg-background-50 p-4">
    <div className="flex items-center justify-between gap-3">
      <h3 className="text-sm font-semibold">Calendar &amp; holidays</h3>
      {module && <button type="button" disabled={Boolean(value?.manualHolidays.length)} className="text-xs font-semibold text-primary-700" onClick={() => onChange(inherited
        ? { ...policy, excludedHolidayIds: canonical ? [] : [...new Set([...policy.excludedHolidayIds, ...(inheritedExcludedIds || []).map(String)])] }
        : null)}>{inherited ? 'Customize this module' : 'Use cohort calendar'}</button>}
    </div>
    <p className="text-xs text-foreground-600">{module
      ? 'Teaching days and times come from the Group, unless you choose a Custom weekly schedule. This section sets days off.'
      : 'Groups set teaching days and times. Modules inherit these holiday settings unless customized.'}</p>
    <p role="note" className="text-xs text-amber-700">Private closures can be previewed here, but cannot currently be saved. Country, public holiday and weekly rest-day settings remain editable.</p>
    {Boolean(value?.manualHolidays.length || hasDraft) && <p role="alert" className="text-xs text-amber-700">{PRIVATE_CLOSURE_SAVE_MESSAGE}</p>}
    {module && Boolean(value?.excludedHolidayIds.length) && <p role="note" className="text-xs text-amber-700">Module holiday exclusions are preview-only and cannot currently be saved.</p>}
    {inherited ? <>
      <p className="text-xs text-foreground-600">Using the cohort calendar: {label}. Weekly rest days: {policy.weekendDays.join(', ') || 'None'}.</p>
      <p className="text-xs text-foreground-500">Edit the cohort calendar for shared changes. Customize this module only if it needs different days off.</p>
    </>
      : <>
        <label className="block text-xs font-semibold">Country
          <select className="mt-1 w-full rounded-lg border border-background-300 bg-white p-2 text-sm" value={policy.country}
            onChange={event => onChange({ ...calendarPreset(reference.countries, event.target.value), manualHolidays: policy.manualHolidays, excludedHolidayIds: policy.excludedHolidayIds })}>
            {reference.countries.filter(item => item.isSupported).map(({ code, label }) => <option key={code} value={code}>{label}</option>)}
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
        <p className="text-xs text-foreground-500">Apply official holiday dates for {label}, separately from weekly rest days and extra holidays.</p>
      </>}
    {selectedCountry?.coverageLabel && <p className="text-xs text-foreground-500">Public holiday coverage: {selectedCountry.coverageLabel}.</p>}
    {foreign && !canonical && !requestKey && <p className="text-xs text-amber-700">Set the start and end dates to load the required holiday years.</p>}
    {requestKey && !ready && !error && <p  className="text-xs"><LoadingSkeleton label={"Loading the saved country calendar…"} /></p>}
    {error && <p role="alert" className="text-xs text-red-700">{error} Change the country/dates or retry from Holiday Calendars.</p>}
    {canonical && !calendar && !moduleError && <LoadingSkeleton label="Loading Module holiday decisions..." />}
    {moduleError && <p role="alert" className="text-xs text-red-700">{moduleError} Your selections have been kept.</p>}
    {canonical && calendar && <fieldset className="max-h-64 space-y-2 overflow-y-auto">
      <legend className="text-xs font-semibold">Module holiday decisions</legend>
      <p className="text-xs">Inherit keeps the Cohort decision. Include and Exclude apply only to this Module. Saving does not move existing sessions or meetings.</p>
      {moduleCalendarRows(calendar, props.decisions ?? calendar.decisions).filter(row => row.eligible || row.moduleDecision).map((row, index) => <label key={row.calendarHolidayId || `${row.id}:${index}`} className="flex items-start gap-2 text-xs">
        <select aria-label={`Decision for ${row.label}`} value={row.moduleDecision || ''} disabled={!row.editable || !props.onDecisionsChange}
          onChange={event => props.onDecisionsChange?.(changeModuleDecision(props.decisions ?? calendar.decisions, row.calendarHolidayId!, event.target.value as 'include' | 'exclude' | ''))}>
          <option value="">Inherit</option><option value="include">Include</option><option value="exclude">Exclude</option>
        </select>
        <span>{row.startDate}: {row.label} — {row.effective ? 'Day off' : 'Not applied'}
          {row.moduleDecision ? ` (${row.moduleDecision})` : ` (inherited: ${row.inherited ? 'day off' : 'teaching permitted'})`}
          {row.decisionUnavailableReason && <span className="block">{row.decisionUnavailableReason}</span>}</span>
      </label>)}
      <button type="button" disabled={!calendar.editableHolidayIds.length || !props.onDecisionsChange}
        onClick={() => props.onDecisionsChange?.(resetModuleDecisions(props.decisions ?? calendar.decisions, calendar.editableHolidayIds))}>Reset editable holiday decisions to inheritance</button>
    </fieldset>}
    {canonical && policy.manualHolidays.map(row => <p key={String(row.id)} className="text-xs">{row.label} (private preview)
      <button type="button" aria-label={`Remove ${row.label}`} onClick={() => update({ manualHolidays: policy.manualHolidays.filter(item => item.id !== row.id) })}>Remove</button></p>)}
    {!canonical && !inherited && value !== null && <>
      <fieldset className="max-h-48 space-y-2 overflow-y-auto">
        <legend className="text-xs font-semibold">Public and extra holidays</legend>
        <p className="text-xs text-foreground-500">Selected dates are days off. Untick a date if teaching should go ahead.</p>
        {[...rows, ...policy.manualHolidays].map(row => <label key={String(row.id)} className="flex items-start gap-2 text-xs">
          <input type="checkbox" checked={!policy.excludedHolidayIds.includes(String(row.id)) && (policy.observePublicHolidays || row.source === 'authored')}
            disabled={!policy.observePublicHolidays && row.source !== 'authored'} onChange={() => toggleHoliday(String(row.id))} />
          <span>{row.startDate}{row.endDate !== row.startDate ? ` – ${row.endDate}` : ''}: {row.label} ({row.source === 'authored' ? 'Extra holiday' : 'Public holiday'})</span>
          {row.source === 'authored' && policy.manualHolidays.some(item => item.id === row.id) && <button type="button" className="ml-auto text-red-700"
            aria-label={`Remove ${row.label}`} onClick={() => update({ manualHolidays: policy.manualHolidays.filter(item => item.id !== row.id) })}>Remove</button>}
        </label>)}
      </fieldset>
    </>}
      <button ref={extraHolidayToggle} type="button" className="text-xs font-semibold text-primary-700"
        aria-expanded={showExtraHoliday} aria-controls={extraHolidayId} onClick={() => setShowExtraHoliday(!showExtraHoliday)}>
        {showExtraHoliday ? 'Hide custom holiday form' : 'Add custom holiday'}
      </button>
      <div id={extraHolidayId} hidden={!showExtraHoliday}>{showExtraHoliday && <fieldset className="space-y-2">
        <legend className="text-xs font-semibold">Custom holiday for this {module ? 'module' : 'cohort'} (optional)</legend>
        <p className="text-xs text-foreground-500">Use this for a one-off break, such as a college break. Leave it empty if no extra holiday is needed.</p>
        <label className="block text-xs">Holiday name<input className="mt-1 w-full rounded-lg border p-2" placeholder="e.g. College break" value={manualName} onChange={event => setManualName(event.target.value)} /></label>
        <div className="flex gap-2">
          <label className="text-xs">First day off<input type="date" className="block rounded-lg border p-2" value={manualStart} onChange={event => setManualStart(event.target.value)} /></label>
          <label className="text-xs">Last day off (optional)<input type="date" className="block rounded-lg border p-2" value={manualEnd} min={manualStart} onChange={event => setManualEnd(event.target.value)} /></label>
        </div>
        <p className="text-xs text-foreground-500">Leave the last day blank for a single day off.</p>
        <button type="button" className="text-xs font-semibold text-primary-700" disabled={!manualName.trim() || !manualStart || Boolean(manualEnd && manualEnd < manualStart)} onClick={() => {
          update({ manualHolidays: [...policy.manualHolidays, { id: `manual:${crypto.randomUUID()}`, label: manualName.trim(), startDate: manualStart, endDate: manualEnd || manualStart, source: 'authored' }] });
          setManualName(''); setManualStart(''); setManualEnd('');
          setShowExtraHoliday(false);
          extraHolidayToggle.current?.focus();
        }}>Add to preview</button>
        {hasDraft && <button type="button" onClick={() => { setManualName(''); setManualStart(''); setManualEnd(''); }}>Discard unfinished holiday draft</button>}
      </fieldset>}</div>
    {!module && value === null && <button type="button" className="text-xs font-semibold text-primary-700" onClick={() => onChange(policy)}>Customize England calendar</button>}
    {!module && value !== null && <button type="button" disabled={Boolean(value.manualHolidays.length)} className="text-xs font-semibold text-primary-700" onClick={() => onChange(null)}>Restore England default</button>}
    <p className="text-xs text-foreground-500">Changes apply to this {module ? 'module' : 'cohort'}. Existing Teams meetings are updated separately.</p>
    {foreign && <p className="text-[11px] text-foreground-500">Public holiday data: <a href="https://calendarific.com" target="_blank" rel="noreferrer">Powered by Calendarific</a>. Future dates may change.</p>}
  </section>;
}
